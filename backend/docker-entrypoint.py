#!/usr/bin/env python3
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import config


# config.js is an object literal with comments, or JSON written below. Consume
# comments and complete strings so examples cannot capture a real setting.
_STRING = r"""(?:'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")"""
_SETTING = re.compile(
    rf"""//[^\r\n]* | /\*[\s\S]*?\*/
         | (?P<name>{_STRING}|[A-Za-z_$][\w$]*) \s*:\s* (?P<value>{_STRING}|true\b|false\b|null\b)
         | {_STRING}""",
    re.VERBOSE,
)


def replace_setting(text: str, key: str, value: str | bool | None) -> tuple[str, int]:
    for match in _SETTING.finditer(text):
        name = match["name"]
        if not name or name.strip("'\"") != key:
            continue
        if isinstance(value, bool) != (match["value"] in ("true", "false")):
            continue
        start, end = match.span("value")
        return text[:start] + json.dumps(value) + text[end:], 1
    return text, 0


def patch_frontend_config() -> None:
    frontend_build_path = os.getenv(
        "LAMB_FRONTEND_BUILD_PATH", "/app/frontend/build")
    config_js_path = Path(frontend_build_path) / "config.js"
    config_js_path.parent.mkdir(parents=True, exist_ok=True)

    base_url = config.LAMB_FRONTEND_BASE_URL
    lamb_server = config.LAMB_FRONTEND_LAMB_SERVER
    enable_debug = config.LAMB_ENABLE_DEBUG
    enable_libraries = config.LAMB_ENABLE_LIBRARIES

    if not config_js_path.exists():
        config_payload = {
            "api": {
                "baseUrl": base_url,
                "lambServer": lamb_server,
            },
            "assets": {"path": "/static"},
            "features": {
                "enableDebugMode": enable_debug,
                "enableLibraries": enable_libraries,
            },
        }
        config_js_path.write_text(
            "window.LAMB_CONFIG = " + json.dumps(config_payload, indent=2) + ";\n", encoding="utf-8")
        return

    text = config_js_path.read_text(encoding="utf-8")
    updates = [
        ("baseUrl", base_url),
        ("lambServer", lamb_server),
        ("enableDebugMode", enable_debug),
        ("enableLibraries", enable_libraries),
    ]

    for key, value in updates:
        text, changed = replace_setting(text, key, value)
        if changed == 0:
            print(f"Warning: key '{key}' not found in {config_js_path}")

    config_js_path.write_text(text, encoding="utf-8")


REQUIREMENTS_STAMP = Path("/usr/local/lib/lamb-requirements.sha256")


def sync_dev_requirements() -> None:
    """Install bind-mounted requirements that are newer than the image.

    In dev mode the backend source is mounted over the image, so a pulled
    requirements.txt can reference packages the image never installed.
    """
    if not config.DEV_MODE:
        return
    requirements = Path(__file__).resolve().parent / "requirements.txt"
    if not requirements.exists():
        return
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
    try:
        installed = REQUIREMENTS_STAMP.read_text(encoding="utf-8").strip()
    except OSError:
        installed = ""
    if digest == installed:
        return
    print("requirements.txt changed since the image was built; installing dependencies...", flush=True)
    result = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--no-cache-dir", "-r", str(requirements)])
    if result.returncode != 0:
        print("Warning: dependency sync failed; rebuild the image with 'docker compose build lamb'", flush=True)
        return
    REQUIREMENTS_STAMP.write_text(digest + "\n", encoding="utf-8")


def main() -> None:
    # Share the generated local secret with every worker in this container.
    os.environ["LAMB_JWT_SECRET"] = config.LAMB_JWT_SECRET
    patch_frontend_config()
    sync_dev_requirements()
    if len(sys.argv) > 1:
        # Handle LAMB_WORKERS configuration
        workers = os.getenv("LAMB_WORKERS")
        if workers and workers.isdigit() and int(workers) > 0:
            # Check if this is a uvicorn command
            if sys.argv[1] == "uvicorn" and "--workers" not in sys.argv:
                # Inject --workers before the command execution
                # Insert after the app argument (typically sys.argv[2])
                cmd = sys.argv[1:3] + ["--workers", workers] + sys.argv[3:]
                os.execvp(cmd[0], cmd)
        os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    main()
