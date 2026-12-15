"""Render Creator request contracts from locally registered FastAPI routes.

Run as a standalone process from backend, with its normal test dependencies.
No HTTP service, browser or model is required.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import inspect
import io
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import textwrap

from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute


HERE = Path(__file__).resolve().parent
CATALOG = HERE / "creator_input_review.json"
REPORT = HERE.parents[1] / "Documentation" / "creator-validation.md"
LIMITS = {
    "minimum": ">=", "maximum": "<=", "exclusiveMinimum": ">", "exclusiveMaximum": "<",
    "minItems": "items >=", "maxItems": "items <=", "minLength": "length >=",
    "maxLength": "length <=", "multipleOf": "multiple of",
}


def code(text):
    return "`" + str(text).replace("`", "&#96;").replace("|", "&#124;").replace("\n", " ") + "`"


def field(spec, name="", required=False, references=None):
    """Describe request types only. Omit examples and never print credential defaults."""
    prefix = (name + ("" if required else "?") + " ") if name else ""

    def child(value):
        return field(value, references=references)

    if "$ref" in spec:
        kind = spec["$ref"].rsplit("/", 1)[-1]
        if references is not None:
            references.add(kind)
    elif "enum" in spec:
        kind = " / ".join(str(value) for value in spec["enum"])
    elif "const" in spec:
        kind = repr(spec["const"])
    elif any(x in spec for x in ("allOf", "anyOf", "oneOf")):
        key = next(x for x in ("allOf", "anyOf", "oneOf") if x in spec)
        kind = (" & " if key == "allOf" else " or ").join(child(x) for x in spec[key])
    elif spec.get("type") == "array":
        kind = "[" + child(spec.get("items", {})) + "]"
    elif isinstance(spec.get("additionalProperties"), dict):
        kind = "map of " + child(spec["additionalProperties"])
    else:
        kind = spec.get("type", "any")
    if "format" in spec:
        kind += " " + spec["format"]
    for keyword, operator in LIMITS.items():
        if keyword in spec:
            kind += f" {operator} {spec[keyword]}"
    if "pattern" in spec:
        kind += " matches " + spec["pattern"]
    if spec.get("uniqueItems"):
        kind += " unique"
    if "default" in spec:
        default = spec["default"]
        if isinstance(default, (list, dict)) and default:
            default = "configured"
        if isinstance(default, str) and (
            re.search("password|secret|token|key|auth|email|url", name, re.I) or len(default) > 40
        ):
            default = "configured"
        kind += " = " + json.dumps(default, ensure_ascii=False)
    return prefix + kind


def model_fields(schema, references):
    required = set(schema.get("required", ()))
    values = [
        code(field(v, k, k in required, references))
        for k, v in schema.get("properties", {}).items()
    ]
    if schema.get("additionalProperties") is False:
        values.append("extra fields refused")
    return ", ".join(values) or code(field(schema, references=references))


def request_fields(operation, key, review, models, references):
    entries = []
    for param in operation.get("parameters", []):
        name = param["name"]
        if param["in"] != "query":
            name = param["in"] + " " + name
        entries.append(code(field(param.get("schema", {}), name, param.get("required"), references)))
    body = operation.get("requestBody")
    if body:
        for mime, data in body["content"].items():
            schema = data["schema"]
            name = schema.get("$ref", "").rsplit("/", 1)[-1]
            kind = {"application/json": "JSON", "application/x-www-form-urlencoded": "Form",
                    "multipart/form-data": "Multipart"}.get(mime, mime)
            if not body.get("required"):
                kind = "Optional " + kind
            if name.startswith("Body_"):
                fields = model_fields(models[name], references)
            else:
                fields = code(field(schema, references=references))
            entries.append(f"{kind} {fields}")
    elif key.split()[0] in ("POST", "PUT", "PATCH"):
        if key not in review["manual"]:
            raise ValueError(f"Review the input contract of {key} before publishing the table")
        entries.append(review["manual"][key] or "No body")
    if key in review["notes"]:
        entries.append(review["notes"][key])
    return "<br>".join(entries) or "No declared inputs"


def direct_checks(handler):
    """A source index, never a claim that all branches execute the named calls."""
    source = ast.parse(textwrap.dedent(inspect.getsource(handler)))
    calls = set()
    for node in ast.walk(source):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", None) or getattr(node.func, "id", "")
        if name.startswith(("validate", "_validate", "require_", "_require_", "sanitize", "normalize",
                            "_normalize", "check_", "ensure_", "verify_", "resolve_", "enforce_")):
            calls.add(name)
        if name in {"invalid", "text_fields", "assistant_input", "_scenario_fields", "read_object",
                    "bulk_user_ids", "positive_id", "config_errors", "is_owner", "model_validate",
                    "read_defaults", "validate_decision", "from_config", "apply_update", "_read_user_message"}:
            calls.add(name)
    return ", ".join(map(code, sorted(calls)))


def render(routes, review, *, links=True):
    routes = [r for r in routes if isinstance(r, APIRoute) and r.path.startswith("/creator/")]
    spec = get_openapi(title="Creator", version="0.9", routes=routes)
    models = spec["components"]["schemas"]
    references = set()
    groups = {}
    seen = set()
    declared = 0
    manual = 0
    for route in routes:
        for method in sorted(route.methods):
            path = route.path_format
            key = method + " " + path.removeprefix("/creator/")
            if key in seen:
                raise ValueError("Duplicate Creator operation " + key)
            seen.add(key)
            operation = spec["paths"][path][method.lower()]
            if operation.get("requestBody"):
                declared += 1
            elif method in ("POST", "PUT", "PATCH"):
                manual += 1
            handler = route.endpoint
            module = handler.__module__
            if module not in review["areas"]:
                raise ValueError(f"Add an input review for {module}")
            fields = request_fields(operation, key, review, models, references)
            label = code(handler.__name__)
            if links:
                filename = module.replace(".", "/") + ".py"
                label = f"[{label}](../backend/{filename}#L{inspect.getsourcelines(handler)[1]})"
            checks = direct_checks(handler)
            row = f"| {code(key)} | {fields} | {label}" + (f"<br>{checks}" if checks else "") + " |"
            groups.setdefault(module, []).append(row)
    if not groups:
        raise ValueError("No Creator routes loaded")
    glossary = {}
    while references - glossary.keys():
        model_name = sorted(references - glossary.keys())[0]
        glossary[model_name] = model_fields(models[model_name], references)
    lines = [
        "# Creator input validation",
        "",
        f"This checkout registers **{len(seen)} operations** at **{len(spec['paths'])} paths**. "
        f"FastAPI declares request bodies for {declared} operations. "
        f"The review accounts for {manual} further POST, PUT or PATCH operations without a declared body, "
        "including actions that take no body.",
        "",
        *review["overview"], "",
        "## Contents", "",
    ]
    ordered = sorted(groups, key=lambda mod: review["areas"][mod][0])
    for module in ordered:
        title = review["areas"][module][0]
        anchor = re.sub(r"[^a-z0-9 ]", "", title.lower()).replace(" ", "-")
        lines.append(f"- [{title}](#{anchor}) ({len(groups[module])})")
    lines.extend(["- [Body models](#body-models)", ""])
    for module in ordered:
        title, client, presentation, server = review["areas"][module]
        lines.extend(["## " + title, ""])
        if client:
            client_link = code(client)
            if links:
                client_link = f"[{client_link}](../frontend/svelte-app/src/{client})"
            lines.extend([f"{client_link} is a starting point for the client flow. {presentation}", ""])
        else:
            lines.extend([presentation, ""])
        lines.extend([server, "", "| Operation under `/creator/` | Request | Handler and direct checks |",
                      "| --- | --- | --- |", *sorted(groups[module]), ""])
    lines.extend(["## Body models", "", "| Model | Fields and declared limits |", "| --- | --- |"])
    for name in sorted(glossary):
        lines.append(f"| {code(name)} | {glossary[name]} |")
    return "\n".join(lines) + "\n"


def isolated_report(*, links=True):
    """Build the actual route table with a temporary local database, outside a live server."""
    from unittest.mock import patch

    if "main" in sys.modules or "config" in sys.modules:
        raise RuntimeError("Run as a separate process before loading the application")
    with tempfile.TemporaryDirectory(prefix="lamb-input-review-") as tmp:
        loopback = "http://127.0.0.1:9"
        env = {
            "LAMB_ENVIRONMENT": "local", "LAMB_DB_PATH": tmp,
            "LAMB_WEB_HOST": loopback, "LAMB_BACKEND_HOST": loopback,
            "LAMB_NEWS_HOME": loopback + "/news/", "LAMB_KB_SERVER": loopback,
            "LAMB_ADMIN_EMAIL": "review@example.invalid", "LAMB_ADMIN_NAME": "Review",
            "OPENAI_BASE_URL": loopback + "/v1", "OPENAI_MODEL": "fixture",
            "PYTHONDONTWRITEBYTECODE": "1", "PATH": os.environ.get("PATH", ""),
            "HOME": tmp,
        }
        for var in ("LAMB_BEARER_TOKEN", "LAMB_JWT_SECRET", "SIGNUP_SECRET_KEY", "LAMB_ADMIN_PASSWORD",
                    "LAMB_KB_SERVER_TOKEN", "LAMB_LIBRARY_TOKEN", "OPENAI_API_KEY"):
            env[var] = secrets.token_hex(32)
        with (patch.dict(os.environ, env, clear=True), patch("dotenv.load_dotenv", return_value=False),
              contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())):
            from main import app
            return render(app.routes, json.loads(CATALOG.read_text(encoding="utf-8")), links=links)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Compare against the committed report")
    parser.add_argument("--standalone", action="store_true", help="Omit checkout-relative file links")
    parser.add_argument("--write", action="store_true", help="Regenerate the documentation in this checkout")
    args = parser.parse_args()
    if args.check and args.write or args.standalone and (args.write or args.check):
        parser.error("Choose one of --check, --write or --standalone.")
    text = isolated_report(links=not args.standalone)
    if args.check:
        if REPORT.read_text(encoding="utf-8") != text:
            raise SystemExit("Creator inputs changed. Review the catalogue and regenerate with --write.")
    elif args.write:
        REPORT.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
