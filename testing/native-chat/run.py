"""Run native chat acceptance on loopback with isolated containers and synthetic users."""

import argparse
import os
from pathlib import Path
import secrets
import subprocess
import time
from urllib.request import urlopen
from uuid import uuid4

root = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser()
parser.add_argument(
    "--image",
    required=True,
    help="Local LAMB backend image with its Python dependencies installed",
)
parser.add_argument(
    "--packaged",
    action="store_true",
    help="Run the shipped image with its own code, compiled assets and container entrypoint",
)
parser.add_argument(
    "--jap",
    action="store_true",
    help="Run the independent model-driven teacher acceptance bank after Playwright",
)
parser.add_argument(
    "--jap-output",
    type=Path,
    help="New output directory for the synthetic JAP receipts",
)
parser.add_argument("--port", type=int, default=19865)
args = parser.parse_args()
if args.jap:
    if not args.jap_output:
        parser.error("--jap requires --jap-output")
    if not os.environ.get("NATIVE_JAP_MODEL", "").strip():
        parser.error("Set NATIVE_JAP_MODEL to a configured llm model for teacher acceptance.")
for name in ("index.html", "m/chat/index.html"):
    if not args.packaged and not (root / "frontend/build" / name).is_file():
        parser.error(
            "Build both the Creator and module-chat frontends before running acceptance"
        )
base = f"http://127.0.0.1:{args.port}"
name = "native-chat-test-" + uuid4().hex[:12]
environment = dict(
    os.environ,
    NATIVE_FIXTURE_URL=base,
    OPENAI_API_KEY="",
    LAMB_DB_PATH="/tmp/native-chat-acceptance",
    PYTHONPATH="/app/backend",
    PYTHONDONTWRITEBYTECODE="1",
    LAMB_WEB_HOST=base,
    LAMB_PUBLIC_BASE_URL=base,
    LAMB_BACKEND_HOST="http://127.0.0.1:9099",
    LAMB_NEWS_HOME="http://127.0.0.1:1",
    HTTP_PROXY="http://127.0.0.1:1",
    HTTPS_PROXY="http://127.0.0.1:1",
    NO_PROXY="127.0.0.1,localhost",
    # The suite covers direct chat for end users, which installations keep off by default.
    LAMB_ALLOW_END_USER_PASSWORD_SIGNIN="true",
)
for key in (
    "NATIVE_FIXTURE_PASSWORD",
    "NATIVE_FIXTURE_SECRET",
    "LAMB_JWT_SECRET",
    "LAMB_BEARER_TOKEN",
    "LAMB_ADMIN_PASSWORD",
):
    environment[key] = secrets.token_hex(32)
environment["LTI_SECRET"] = environment["NATIVE_FIXTURE_SECRET"]
settings = [
    arg
    for key in [
        "NATIVE_FIXTURE_PASSWORD",
        "NATIVE_FIXTURE_SECRET",
        "LAMB_JWT_SECRET",
        "LAMB_BEARER_TOKEN",
        "LAMB_ADMIN_PASSWORD",
        "LTI_SECRET",
        "OPENAI_API_KEY",
        "LAMB_DB_PATH",
        "PYTHONPATH",
        "PYTHONDONTWRITEBYTECODE",
        "LAMB_WEB_HOST",
        "LAMB_PUBLIC_BASE_URL",
        "LAMB_BACKEND_HOST",
        "LAMB_NEWS_HOME",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "LAMB_ALLOW_END_USER_PASSWORD_SIGNIN",
    ]
    for arg in ("-e", key)
]


def docker(*command, check=True):
    return subprocess.run(
        ["docker", *command], env=environment, check=check, stdout=subprocess.DEVNULL
    )


docker("network", "create", name)
try:
    docker(
        "run",
        "--rm",
        "-d",
        "--name",
        name,
        "--network",
        name,
        "-p",
        f"127.0.0.1:{args.port}:9099",
        "-p",
        f"127.0.0.1:{args.port + 1}:9098",
        "-p",
        f"127.0.0.1:{args.port + 2}:{args.port + 2}",
        *(
            []
            if args.packaged
            else [
                "-v",
                f"{root}/backend:/app/backend:ro",
                "-v",
                f"{root}/frontend:/app/frontend:ro",
            ]
        ),
        "-v",
        f"{root}/testing/native-chat:/app/native-test:ro",
        "--env-file",
        str(root / "backend/.env.example"),
        *settings,
        "--entrypoint",
        "sh",
        args.image,
        "-c",
        "python /app/native-test/seed.py && exec "
        + ("python docker-entrypoint.py " if args.packaged else "")
        + "uvicorn main:app --no-access-log --host 0.0.0.0 --port 9099",
    )
    for _ in range(60):
        try:
            with urlopen(base + "/status", timeout=1) as response:
                if response.status == 200:
                    break
        except OSError:
            time.sleep(0.5)
    else:
        raise RuntimeError("The disposable app did not become ready")
    environment["NATIVE_OIDC_BASE"] = f"https://127.0.0.1:{args.port + 1}"
    environment["NATIVE_OIDC_ISSUER"] = f"https://127.0.0.1:{args.port + 2}"
    docker(
        "exec",
        "-d",
        "-e",
        "LAMB_PUBLIC_BASE_URL=" + environment["NATIVE_OIDC_BASE"],
        "-e",
        f"NATIVE_PLATFORM_PORT={args.port + 2}",
        name,
        "python",
        "/app/native-test/oidc_platform.py",
    )
    docker("exec", name, "python", "/app/native-test/ready.py", str(args.port + 2))
    subprocess.run(
        ["node", str(root / "testing/playwright/tests/native-chat.mjs")],
        env=environment,
        check=True,
    )
    if args.jap:
        docker("exec", name, "python", "/app/native-test/named_review.py")
        environment["NATIVE_RUN_CONTAINER"] = name
        for key in ["HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "PYTHONPATH"]:
            if key in os.environ:
                environment[key] = os.environ[key]
            else:
                environment.pop(key, None)
        subprocess.run(
            ["python3", str(root / "testing/native-chat/jap.py"), str(args.jap_output)],
            env=environment,
            check=True,
        )

finally:
    docker("stop", name, check=False)
    docker("network", "rm", name, check=False)
