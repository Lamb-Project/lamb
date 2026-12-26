#!/usr/bin/env python3
"""Build a selected LAMB checkout or check one explicit Compose deployment."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import time

import native_backup

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ("lamb",)
REVISION_LABEL = '{{index .Config.Labels "org.opencontainers.image.revision"}}'
PROBE = """
import json
import os
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

opener = build_opener(ProxyHandler({}))
root = Path(os.environ.get("LAMB_FRONTEND_BUILD_PATH") or "/app/frontend/build")
def get(url):
    with opener.open(url, timeout=5) as response:
        if response.status != 200:
            raise SystemExit(1)
        return response.read()

host = 'http://127.0.0.1:9099'
status = json.loads(get(host + '/status'))
if status.get('status') is not True:
    raise SystemExit(1)
if status.get('library') is not True:
    raise SystemExit('The Library could not open its storage')
for page in ('/', '/m/chat/', '/m/file-eval/'):
    expected = (root / page.strip('/') / 'index.html').read_bytes()
    if not expected or get(host + page) != expected:
        raise SystemExit(1)
config = get(host + '/config.js')
if not config or config != (root / 'config.js').read_bytes():
    raise SystemExit('Frontend configuration differs from the release')
if any(key in config.lower() for key in (b'enableopenwebui', b'openwebuiserver')):
    raise SystemExit('Obsolete chat settings found in the served configuration')
"""
OLD_KB_PROBE = "get('http://kb:9090/health')\n"


def output(*command):
    return subprocess.check_output(command, cwd=ROOT, text=True, timeout=30).strip()


def compose_command(args):
    command = ["docker", "compose", "--env-file", str(args.env_file.absolute())]
    if args.project_name:
        command += ["--project-name", args.project_name]
    command += ["-f", str(ROOT / "docker-compose.next.yaml")]
    if args.production:
        command += ["-f", str(ROOT / "docker-compose.next.prod.yaml")]
    if args.gpu:
        command += ["--profile", "ollama"]
        command += ["-f", str(ROOT / "docker-compose.next.gpu.yaml")]
    for path in args.file:
        command += ["-f", str(path.absolute())]
    return command


def checkout_revision(expected):
    head = output("git", "rev-parse", "--verify", "HEAD")
    if not re.fullmatch(r"[a-f0-9]{40}", head) or (expected and head != expected):
        raise ValueError("The selected revision differs from this checkout.")
    dirty = output("git", "status", "--porcelain", "--untracked-files=normal", "--",
                   "backend", "frontend", "lamb-kb-server-stable",
                   "docker-compose.next*.yaml", ".dockerignore", "scripts")
    if dirty:
        raise ValueError("The build sources differ from the selected commit. Review git status first.")
    return head


def inspect_services(command, expected, services=SERVICES):
    results = {}
    for service in services:
        ids = output(*command, "ps", "-q", service).splitlines()
        if not ids:
            raise ValueError(f"No running {service} in this Compose project.")
        for container in ids:
            image = output("docker", "inspect", "--type", "container", "--format", "{{.Image}}", container)
            revision = output("docker", "image", "inspect", "--format", REVISION_LABEL, image)
            if expected and revision != expected:
                raise ValueError(f"{service} is not running revision {expected}.")
            results[container] = (service, image, revision)
    if len({r for _, _, r in results.values()}) > 1:
        raise ValueError("Application images report different revisions.")
    return results


def verify(command, expected, wait, services=SERVICES):
    probe = PROBE + (OLD_KB_PROBE if "kb" in services else "")
    deadline = time.monotonic() + wait
    while True:
        try:
            running = inspect_services(command, expected, services)
            check = subprocess.run([*command, "exec", "-T", "lamb", "python", "-c", probe],
                                   cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40)
            if check.returncode:
                raise ValueError("A service endpoint, the Library or a packaged frontend did not pass the internal "
                                 "checks. Look at the LAMB log.")
            if inspect_services(command, expected, services) != running:
                raise ValueError("The containers changed during verification.")
            break
        except (ValueError, subprocess.SubprocessError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)
    for service, image, revision in running.values():
        shown = revision if re.fullmatch("[a-f0-9]{40}", revision) else "unrecorded"
        print(f"{service}  {image}  revision {shown}")
    print("LAMB status, Creator, student chat and assessment passed inside the project."
          + (" The old KB Server answers." if "kb" in services else ""))
    if not expected:
        print("No expected revision supplied. Check the revision above before any import.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("verify", "deploy"))
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("-p", "--project-name")
    parser.add_argument("--production", action="store_true", help="Include the Caddy overlay.")
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("-f", "--file", type=Path, action="append", default=[], help="Additional Compose override.")
    parser.add_argument("--expected-revision", help="Full 40-character commit ID.")
    parser.add_argument("--existing", action="store_true", help="Require a previously installed native project.")
    parser.add_argument("--backup-dir", type=Path,
                        help="Private parent for verified stopped-volume copies on the Docker host. "
                             "Defaults to ~/.local/state/lamb/backups. Back up configuration and keys separately.")
    parser.add_argument("--wait", type=int, help="Seconds to retry health checks after startup.")
    args = parser.parse_args()
    expected = args.expected_revision
    if expected and not re.fullmatch("[a-f0-9]{40}", expected):
        parser.error("Provide the complete Git commit ID.")
    if args.wait is not None and args.wait < 0:
        parser.error("--wait cannot be negative")
    if not args.env_file.is_file():
        parser.error("The environment file is missing. For a new installation run scripts/setup.sh first.")
    command = compose_command(args)
    deploy = args.action == "deploy"
    try:
        if deploy:
            expected = checkout_revision(expected)
        if expected:
            os.environ.update(LAMB_BUILD_REVISION=expected, LAMB_IMAGE_TAG=expected)
        subprocess.run([*command, "config", "--quiet"], cwd=ROOT, check=True)
        services = SERVICES
        if native_backup.has_old_kb(command):
            services = (*SERVICES, "kb")
            command += ["--profile", native_backup.OLD_KB]
            # A blank address meant the bundled service in earlier releases.
            environment = json.loads(output(*command, "config", "--format", "json"))["services"]["lamb"]["environment"]
            if not environment.get("LAMB_KB_SERVER"):
                os.environ["LAMB_KB_SERVER"] = "http://kb:9090"
            print("This school has Knowledge Bases on the old KB Server, so that service stays.", flush=True)
        if deploy:
            if args.existing and not output(*command, "ps", "--all", "-q", "lamb"):
                raise ValueError("No existing native LAMB service in this project. Check the server's Compose layout.")
            print(f"Building LAMB revision {expected}", flush=True)
            subprocess.run([*command, "build", *services], cwd=ROOT, check=True)
            checkout_revision(expected)
            school = native_backup.existing_school(command)
            if args.existing and not school:
                raise ValueError("The installed school could not be located for backup.")
            if school:
                if output("docker", "image", "inspect", "--format", REVISION_LABEL, school.image) != expected:
                    raise ValueError("The backup image differs from the selected revision.")
                native_backup.preserve(command, school, args.backup_dir)
            subprocess.run([*command, "up", "-d", "--no-build"], cwd=ROOT, check=True)
        wait = args.wait if args.wait is not None else (600 if deploy else 0)
        verify(command, expected, wait, services)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"LAMB {args.action} failed. {exc}\n")


if __name__ == "__main__":
    main()
