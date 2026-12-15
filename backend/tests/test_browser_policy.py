"""Report first, preserve the stricter application policies and the LTI protocol."""
import base64
import hashlib
import json
import re
from unittest.mock import patch

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.testclient import TestClient

REPORT = "content-security-policy-report-only"
ENFORCE = "content-security-policy"


def digest(script):
    return "'sha256-" + base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() + "'"


@pytest.mark.parametrize("route", ["/docs", "/lamb/docs", "/docs/oauth2-redirect", "/lamb/redoc"])
def test_api_documentation_keeps_a_narrow_development_policy(route):
    import main
    response = TestClient(main.app).get(route)
    assert response.status_code == 200 and REPORT in response.headers
    policy = response.headers[REPORT]
    assert "frame-ancestors 'none'" in policy and "report-uri /csp-report" in policy
    for script in re.findall(r"<script>(.*?)</script>", response.text, re.S):
        assert digest(script) in policy
    assert "https://cdn.jsdelivr.net" in policy
    assert "'unsafe-eval'" not in policy


def client(tmp_path, mode, frames="", connections=""):
    from lamb import browser_policy
    from lamb.lti13.protocol import script_page
    from lamb.media_policy import page_csp
    build = tmp_path / "index.html"
    build.write_text('<script src="/config.js"></script><script>\r\n run("é");\r\n</script>',
                     encoding="utf-8")
    app = FastAPI(docs_url=None, redoc_url=None)
    policy = browser_policy.Policy(mode, frames, connections)
    app.add_middleware(browser_policy.ContentPolicy, policy=policy)

    @app.get("/creator")
    def index(request: Request):
        return browser_policy.spa_page(request, build)

    @app.get("/chat")
    def chat(request: Request):
        return browser_policy.spa_page(request, build, headers={
            ENFORCE: page_csp(["school.example", "youtube.com"]), "Cache-Control": "no-store"})

    @app.get("/launch")
    def launch():
        return script_page("start()", form_redirect_origin="https://moodle.example")

    @app.get("/simple")
    def simple():
        return HTMLResponse("<script>untrusted()</script>", status_code=403)

    @app.get("/locked")
    def locked():
        return HTMLResponse("no", headers={ENFORCE: "default-src 'none'; frame-ancestors 'none'; sandbox"})

    @app.get("/stream")
    def stream():
        return Response("data", media_type="text/event-stream")

    return TestClient(app)


@pytest.mark.parametrize("mode,header", [("report-only", REPORT), ("enforce", ENFORCE)])
def test_bootstrap_allowlist_is_build_specific_and_other_html_is_never_hashed(tmp_path, mode, header):
    api = client(tmp_path, mode)
    result = api.get("/creator")
    assert result.status_code == 200
    assert (ENFORCE in result.headers) == (mode == "enforce")
    policy = result.headers[header]
    marker = digest('\n run("é");\n')
    assert marker in policy and "script-src 'self' " + marker in policy
    assert "connect-src 'self';" in policy and "frame-ancestors 'none'" in policy
    assert "default-src 'self'" in policy and "form-action 'self'" in policy
    assert "base-uri 'self'" in policy and "style-src 'self' 'unsafe-inline'" in policy
    assert "cdn.jsdelivr" not in policy and "'unsafe-eval'" not in policy
    assert "report-to lamb-csp" in policy and 'lamb-csp="/csp-report"' in result.headers["reporting-endpoints"]
    (tmp_path / "index.html").write_text("<script>updated()</script>")
    changed = api.get("/creator").headers[header]
    assert digest("updated()") in changed and marker not in changed
    refusal = api.get("/simple")
    assert refusal.status_code == 403 and "sha256-" not in refusal.headers[header]
    assert header not in api.get("/stream").headers


@pytest.mark.parametrize("mode,header", [("report-only", REPORT), ("enforce", ENFORCE)])
def test_nonced_handoffs_and_organization_media_survive(tmp_path, mode, header):
    api = client(tmp_path, mode, "'self' https://moodle.example:9443", "https://api.example")
    handoff = api.get("/launch")
    nonce = re.search('nonce="([^"]+)"', handoff.text)[1]
    for h in {ENFORCE, header}:
        assert "'nonce-" + nonce + "'" in handoff.headers[h]
        assert "form-action 'self' https://moodle.example" in handoff.headers[h]
    assert "frame-ancestors 'self' https://moodle.example:9443" in handoff.headers[header]
    locked = api.get("/locked").headers[header]
    assert "frame-ancestors 'none'" in locked and "sandbox" in locked and "moodle.example" not in locked
    response = api.get("/chat")
    assert response.headers["cache-control"] == "no-store"
    assert "https://*.school.example" in response.headers[ENFORCE]
    policy = response.headers[header]
    assert "https://*.school.example" in policy and "https://www.youtube-nocookie.com" in policy
    assert "connect-src 'self' https://api.example;" in policy and "unsafe-eval" not in policy
    assert "school.example" not in api.get("/creator").headers[header]


def test_off_keeps_only_the_old_headers(tmp_path):
    api = client(tmp_path, "off")
    assert ENFORCE not in api.get("/creator").headers
    response = api.get("/launch")
    assert "nonce-" in response.headers[ENFORCE] and REPORT not in response.headers


@pytest.mark.parametrize("origin", [
    "*", "https://*.example", "https://a.example/path", "data:", "https://a.example;",
    "https://a.example?x=1", "http://insecure.example", "https://u@a.example", "https://a.example\nbad",
    "https://a.example:99999", "https://a.example/#frag",
])
def test_bad_operator_settings_fail_early(origin):
    from lamb.browser_policy import Policy
    with pytest.raises(ValueError):
        Policy("enforce", origin)
    with pytest.raises(ValueError):
        Policy("enforce", "", origin)


def test_invalid_mode_is_not_silently_disabled():
    from lamb.browser_policy import Policy
    with pytest.raises(ValueError):
        Policy("enfroce")


def test_report_receiver_keeps_only_known_directives_and_throttles_warnings():
    import main
    from lamb import browser_policy
    api = TestClient(main.app)
    legacy = {"csp-report": {"document-uri": "https://lamb.example/?PRIVATE",
                            "effective-directive": "frame-ancestors", "disposition": "report"}}
    modern = [{"type": "csp-violation", "body": {"sample": "PRIVATE", "effectiveDirective": "img-src",
                                               "disposition": "enforce"}}]
    with patch.object(browser_policy, "logger") as log, patch.object(browser_policy, "_next_notice", {}):
        for kind, body in (("application/csp-report", legacy), ("application/reports+json", modern)):
            for _ in range(3):
                reply = api.post("/csp-report", headers={"Content-Type": kind}, content=json.dumps(body))
                assert reply.status_code == 204 and not reply.content
        legacy["csp-report"]["effective-directive"] = "PRIVATE"
        api.post("/csp-report", headers={"Content-Type": "application/csp-report"}, content=json.dumps(legacy))
        assert log.warning.call_count == 2
        logged = str(log.warning.call_args_list)
        assert "PRIVATE" not in logged and "frame-ancestors" in logged and "img-src" in logged
    assert api.post("/csp-report", json={}).status_code == 415
    kind = {"Content-Type": "application/csp-report"}
    assert api.post("/csp-report", headers=kind, content=b"x" * 32769).status_code == 413
    assert api.post("/csp-report", headers=kind, content=b"{").status_code == 400
