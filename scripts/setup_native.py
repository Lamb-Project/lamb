#!/usr/bin/env python3
"""Create the first native LAMB configuration without changing a running service."""
from __future__ import annotations

import argparse
import base64
import getpass
import ipaddress
import os
from pathlib import Path
import re
import secrets
import shlex
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def ask(prompt, default):
    return input(f"{prompt} [{default}] ").strip() or default


def address(value, *, origin=False):
    parsed = urlsplit(value)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.fragment or parsed.query or (origin and parsed.path not in ("", "/"))
            or re.search(r"[\s\\$#?]", value) or parsed.port == 0):
        raise ValueError("Provide an HTTP(S) URL without credentials or query parameters.")
    try:
        ipaddress.ip_address(parsed.hostname)
    except ValueError:
        if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                   for part in parsed.hostname.split(".")):
            raise ValueError("Use a valid hostname or IP address.") from None
    return parsed


def env_value(value):
    # Compose treats single quoted values literally, including dollar signs.
    value = str(value)
    if any(ord(c) < 32 or ord(c) == 127 for c in value) or value.endswith("\\"):
        raise ValueError("Settings must be single lines without a trailing backslash.")
    return "'" + value.replace("'", "\\'") + "'"


def render(template, settings):
    remaining = settings.copy()
    lines = []
    for line in template.splitlines():
        match = re.match(r"^(?:# )?([A-Z][A-Z_0-9]*)=", line)
        if match and match[1] in remaining:
            line = match[1] + "=" + env_value(remaining.pop(match[1]))
        lines.append(line)
    if remaining:
        raise ValueError("Missing template entries for " + ", ".join(sorted(remaining)))
    return "\n".join(lines) + "\n"


def install_file(path, contents):
    # The complete private file becomes visible in one step. A concurrent setup
    # or symlink at the destination can never be overwritten.
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8") as temp:
        temp.write(contents)
        temp.flush()
        os.fchmod(temp.fileno(), 0o600)
        os.link(temp.name, path)


def configure(args):
    interactive = not args.defaults
    prompt = ask if interactive else lambda _label, default: default
    port = args.port if args.port is not None else (9099 if args.production else int(prompt("Local LAMB port", "9099")))
    if not 1 <= port <= 65535 or port in (9090, 11434):
        raise ValueError("Choose a free port from 1 to 65535 other than 9090 or 11434.")
    url = args.url or prompt("Public LAMB URL", "" if args.production else f"http://localhost:{port}")
    origin = address(url, origin=True)
    if args.production and (origin.scheme != "https" or origin.port not in (None, 443) or ":" in origin.hostname):
        raise ValueError("The Caddy overlay needs an HTTPS hostname on port 443.")
    url = url.rstrip("/")
    email = args.admin_email or prompt("First administrator email", "" if args.production else "admin@example.invalid")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+", email) or (args.production and email.endswith(".invalid")):
        raise ValueError("Provide the administrator's email address.")
    name = prompt("First administrator name", "Admin User")
    password = getpass.getpass("Administrator password (blank generates one) ") if interactive else ""
    if len(password.encode("utf-8")) > 72:
        raise ValueError("The administrator password can contain at most 72 UTF-8 bytes.")
    if password and args.production:
        # Use the same standard-library-only rule as backend startup.
        sys.path.insert(0, str(ROOT / "backend"))
        try:
            from lamb.admin_password import validate_production_password
        finally:
            sys.path.pop(0)
        validate_production_password(password, email)
    if password and password != getpass.getpass("Repeat password "):
        raise ValueError("The administrator passwords differ.")
    bearer = getpass.getpass("Backend bearer secret (blank generates one) ") if interactive else ""
    kb_key = secrets.token_urlsafe(32)
    result = {
        "LAMB_WEB_HOST": url, "LAMB_BACKEND_HOST": url,
        "LAMB_ADMIN_EMAIL": email, "LAMB_ADMIN_NAME": name,
        "LAMB_ADMIN_PASSWORD": password or secrets.token_urlsafe(24),
        "LAMB_BEARER_TOKEN": bearer or secrets.token_urlsafe(32),
        "LAMB_JWT_SECRET": secrets.token_urlsafe(32), "SIGNUP_SECRET_KEY": secrets.token_urlsafe(32),
        "LAMB_LIBRARY_TOKEN": secrets.token_urlsafe(32),
        # A new school does not run the old KB Server. The production overlay still asks for its token.
        "LAMB_KB_SERVER": "", "LAMB_KB_SERVER_TOKEN": kb_key, "LAMB_API_KEY": kb_key,
        "LAMB_MOODLE_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    }
    if args.production:
        result.update(CADDY_EMAIL=email, LAMB_PUBLIC_HOST=origin.hostname, KB_HOME_URL=url + "/kb")
    else:
        result["LAMB_PORT"] = port
    provider = prompt("First chat provider (later, openai, ollama)", "later").lower()
    if provider == "openai":
        endpoint = prompt("OpenAI-compatible base URL", "https://api.openai.com/v1").rstrip("/")
        address(endpoint)
        key = getpass.getpass("Provider API key ")
        if not key:
            raise ValueError("An API key is required. Choose later to configure this provider after setup.")
        model = prompt("Default model", "gpt-5-mini")
        models = [item.strip() for item in prompt("Enabled model IDs, comma separated", model).split(",")]
        if not all(models) or model not in models:
            raise ValueError("Include the default model in the enabled model list.")
        result.update(OPENAI_ENABLED="true", OPENAI_BASE_URL=endpoint,
                      OPENAI_API_KEY=key, OPENAI_MODEL=model, OPENAI_MODELS=",".join(dict.fromkeys(models)))
    elif provider == "ollama":
        endpoint = prompt("Ollama URL reachable from LAMB", "http://ollama:11434").rstrip("/")
        address(endpoint)
        model = prompt("Installed Ollama chat model", "")
        if not model:
            raise ValueError("Provide an installed chat model or choose later.")
        result.update(OPENAI_ENABLED="false", OLLAMA_BASE_URL=endpoint,
                      OLLAMA_MODEL=model, OLLAMA_DEFAULT_MODEL=model)
        if urlsplit(endpoint).hostname == "ollama":
            result["COMPOSE_PROFILES"] = "ollama"
    elif provider != "later":
        raise ValueError("Choose later, openai or ollama.")
    if provider != "later":
        result.update(GLOBAL_DEFAULT_MODEL_PROVIDER=provider, GLOBAL_DEFAULT_MODEL_NAME=model)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--defaults", action="store_true", help="Generate secrets and defer provider setup without prompts.")
    parser.add_argument("--production", action="store_true", help="Use the included HTTPS Caddy overlay.")
    parser.add_argument("--url", help="Public origin including http:// or https://.")
    parser.add_argument("--port", type=int, help="Local loopback port (default 9099).")
    parser.add_argument("--admin-email")
    args = parser.parse_args()
    if args.production and args.port is not None:
        parser.error("--port only applies to the loopback installation")
    path = args.env_file.absolute()
    if path.exists() or path.is_symlink():
        parser.error(f"{path} already exists. The existing configuration is unchanged.")
    if not args.defaults and not sys.stdin.isatty():
        parser.error("Use an interactive terminal or --defaults to generate a configuration.")
    try:
        settings = configure(args)
        install_file(path, render((ROOT / ".env.next.example").read_text(encoding="utf-8"), settings))
    except (ValueError, EOFError, OSError, KeyboardInterrupt) as exc:
        parser.exit(1, f"Setup stopped. {exc or 'No settings saved.'}\n")
    print(f"Created {path} (0600). Keep a private backup, including the Moodle encryption key.")
    print("The initial administrator password is in LAMB_ADMIN_PASSWORD in that file.")
    print("Review the settings, then run these commands from the project root.")
    flags = "--env-file " + shlex.quote(str(path)) + (" --production" if args.production else "")
    print(f"bash scripts/deploy-native.sh {flags}")
    print(f"bash scripts/verify-deployment.sh {flags}")


if __name__ == "__main__":
    main()
