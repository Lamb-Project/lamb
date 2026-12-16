"""Browser policy for HTML served by LAMB. Never inspect a stream or hash user content."""
import base64
import hashlib
import json
import logging
import os
import re
import time
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import FileResponse, Response

logger = logging.getLogger(__name__)
_CSP = "Content-Security-Policy"
_REPORT = _CSP + "-Report-Only"
_DESTINATION = "/csp-report"
_SPA = "lamb.spa_scripts"


def _origins(setting):
    """Only explicit origins. Refuse paths, broad patterns and additional directives."""
    if len(setting) > 2048 or any(ord(c) < 32 or ord(c) > 126 for c in setting):
        raise ValueError("Invalid browser policy setting")
    result = []
    for value in setting.replace(",", " ").split():
        if value == "'self'":
            result.append(value)
            continue
        parsed = urlsplit(value)
        host = parsed.hostname
        if not (re.fullmatch(r"https?://(?:[A-Za-z0-9.-]+|\[::1\])(?::[0-9]+)?/?", value)
                and host and (host == "::1" or all(
                    re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                    for label in host.split(".")))
                and (parsed.scheme == "https" or host in {"localhost", "127.0.0.1", "::1"})
                and parsed.port != 0):
            raise ValueError("Use exact HTTPS origins for the browser policy")
        result.append(value.rstrip("/"))
    return " ".join(dict.fromkeys(result))


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inline = False
        self.hashes = []

    def handle_starttag(self, tag, attrs):
        self.inline = tag == "script" and "src" not in dict(attrs)

    def handle_endtag(self, tag):
        self.inline = False

    def handle_data(self, data):
        if self.inline and data.strip():
            digest = hashlib.sha256(data.encode("utf-8")).digest()
            self.hashes.append("'sha256-" + base64.b64encode(digest).decode("ascii") + "'")


def _hashes(html):
    parser = _Scripts()
    parser.feed(html.replace("\r\n", "\n").replace("\r", "\n"))
    parser.close()
    return " ".join(parser.hashes)


@lru_cache(maxsize=12)
def _build_scripts(path, mtime_ns, size, inode):
    # The stat fields invalidate the cache after an atomic frontend rebuild.
    return _hashes(path.read_text(encoding="utf-8"))


def spa_page(request: Request, index, headers=None):
    """Call only for the three fixed, operator-built index files in main.py."""
    path = Path(index)
    stat = path.stat()
    request.scope[_SPA] = _build_scripts(path, stat.st_mtime_ns, stat.st_size, stat.st_ino)
    return FileResponse(path, headers=headers)


def _docs_scripts(scope):
    # Development-only. Generate hashes from FastAPI's trusted HTML templates.
    # A user URL ending in /docs (or a static file) never receives these exceptions.
    endpoint = scope.get("endpoint")
    if getattr(endpoint, "__module__", "") != "fastapi.applications":
        return None
    from fastapi.openapi.docs import get_swagger_ui_html, get_swagger_ui_oauth2_redirect_html
    app = scope["app"]
    if endpoint.__name__ == "redoc_html":
        return ""
    if endpoint.__name__ == "swagger_ui_redirect":
        return _hashes(get_swagger_ui_oauth2_redirect_html().body.decode())
    if endpoint.__name__ == "swagger_ui_html":
        root = scope.get("root_path", "").rstrip("/")
        redirect = app.swagger_ui_oauth2_redirect_url
        html = get_swagger_ui_html(
            openapi_url=root + app.openapi_url, title=app.title + " - Swagger UI",
            oauth2_redirect_url=root + redirect if redirect else None,
            init_oauth=app.swagger_ui_init_oauth, swagger_ui_parameters=app.swagger_ui_parameters,
        )
        return _hashes(html.body.decode())
    return None


class Policy:
    def __init__(self, mode="report-only", ancestors="", connections=""):
        self.mode = mode.strip().lower()
        if self.mode not in {"report-only", "enforce", "off"}:
            raise ValueError("LAMB_CSP_MODE must be report-only, enforce or off")
        self.frames = _origins(ancestors) or "'none'"
        self.connections = _origins("'self' " + connections)

    @classmethod
    def from_env(cls):
        return cls(os.getenv("LAMB_CSP_MODE", "report-only"),
                   os.getenv("LAMB_CSP_FRAME_ANCESTORS", ""),
                   os.getenv("LAMB_CSP_CONNECT_ORIGINS", ""))

    def apply(self, scope, headers):
        existing = headers.get(_CSP, "")
        previous = {}
        for directive in existing.split(";"):
            name, _, sources = directive.strip().partition(" ")
            if name:
                previous.setdefault(name, sources)
        if previous and _SPA not in scope:
            # Hand-offs use per-response nonces, and OIDC has an exact form
            # destination. Keep the existing rules, including sandbox.
            policy = previous
        else:
            docs = _docs_scripts(scope)
            hashes = scope.get(_SPA, "") if docs is None else docs
            policy = {
                "default-src": "'self'",
                "script-src": ("'self' " + hashes).strip(),
                "style-src": "'self' 'unsafe-inline'",
                "img-src": "'self' data: blob:",
                "connect-src": self.connections,
                "object-src": "'none'",
                "base-uri": "'self'",
                "form-action": "'self'",
                "frame-src": "'none'",
            }
            if docs is not None:
                policy["script-src"] += " https://cdn.jsdelivr.net"
                policy["style-src"] += " https://cdn.jsdelivr.net https://fonts.googleapis.com"
                policy["font-src"] = "'self' https://fonts.gstatic.com"
                policy["img-src"] += " https://fastapi.tiangolo.com"
            if _SPA in scope:
                # The native chat already derives these from the activity's school.
                for name in ("img-src", "media-src", "frame-src"):
                    if name in previous:
                        policy[name] = previous[name]
        policy.setdefault("frame-ancestors", self.frames)
        policy["report-uri"] = _DESTINATION
        policy["report-to"] = "lamb-csp"
        headers["Reporting-Endpoints"] = f'lamb-csp="{_DESTINATION}"'
        headers[_REPORT if self.mode == "report-only" else _CSP] = "; ".join(
            f"{name} {sources}".rstrip() for name, sources in policy.items())


class ContentPolicy:
    def __init__(self, app, policy):
        self.app, self.policy = app, policy

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self.policy.mode == "off":
            return await self.app(scope, receive, send)

        async def send_with_policy(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                media = headers.get("content-type", "").partition(";")[0].strip().lower()
                if media in {"text/html", "application/xhtml+xml"}:
                    self.policy.apply(scope, headers)
            await send(message)

        await self.app(scope, receive, send_with_policy)


# Browser reports can include full URLs, script fragments and private activity
# identifiers. Discard these fields. Bound both the body and possible log volume.
_KNOWN = frozenset("""
    default-src script-src script-src-elem script-src-attr style-src style-src-elem
    style-src-attr connect-src img-src media-src object-src worker-src font-src
    frame-src child-src manifest-src base-uri form-action frame-ancestors
""".split())
_next_notice = {}


def _notice(body):
    if not isinstance(body, dict):
        return
    directive = body.get("effectiveDirective") or body.get("effective-directive")
    disposition = body.get("disposition")
    if not isinstance(directive, str) or directive not in _KNOWN or disposition not in ("enforce", "report"):
        return
    now = time.monotonic()
    key = directive, disposition
    if now >= _next_notice.get(key, 0):
        _next_notice[key] = now + 60
        logger.warning("Browser policy violation (%s, %s)", directive, disposition)


async def receive_report(request: Request):
    kind = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if kind not in {"application/csp-report", "application/reports+json"}:
        return Response(status_code=415)
    data = bytearray()
    async for chunk in request.stream():
        if len(chunk) + len(data) > 32768:
            return Response(status_code=413)
        data.extend(chunk)
    try:
        report = json.loads(data)
    except (ValueError, RecursionError):
        return Response(status_code=400)
    if kind == "application/csp-report" and isinstance(report, dict):
        _notice(report.get("csp-report"))
    if kind == "application/reports+json" and isinstance(report, list):
        for row in report:
            if isinstance(row, dict) and row.get("type") == "csp-violation":
                _notice(row.get("body"))
    return Response(status_code=204)
