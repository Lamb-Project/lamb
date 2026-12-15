"""The admin settings panel and compatibility route share the same contract."""
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from creator_interface import assistant_router, organization_router
from lamb.auth_context import AuthContext, get_auth_context


@pytest.fixture
def settings(monkeypatch):
    service = Mock()
    service.get_assistant_defaults.return_value = {"system_prompt": "Hello"}
    service.update_assistant_defaults.side_effect = lambda slug, cfg: {
        "message": "saved", "assistant_defaults": cfg}
    for module in (assistant_router, organization_router):
        monkeypatch.setattr(module, "OrganizationService", lambda: service)
    ctx = AuthContext(user={"email": "teacher@test.invalid"}, token_payload={},
                      is_org_admin=True, organization={"id": 8, "slug": "orchard"})
    app = FastAPI()
    app.include_router(organization_router.router, prefix="/admin")
    app.include_router(assistant_router.router, prefix="/assistant")
    app.dependency_overrides[get_auth_context] = lambda: ctx
    with TestClient(app, headers={"Authorization": "Bearer fixture"}) as client:
        yield client, ctx, service


def path(route="admin", slug="orchard"):
    return f"/{route}/organizations/{slug}/assistant-defaults"


@pytest.mark.parametrize("route", ["assistant", "admin"])
def test_scoped_updates(settings, route):
    client, ctx, service = settings
    assert client.put(path(route, "other"), json={}).status_code == 403
    ctx.is_org_admin = False
    assert client.put(path(route), json={}).status_code == 403
    service.update_assistant_defaults.assert_not_called()
    ctx.is_system_admin = True
    assert client.put(path(route, "other"), json={}).status_code == 200
    service.update_assistant_defaults.assert_called_once_with("other", {})


def test_scoped_read(settings):
    client, ctx, service = settings
    assert client.get(path()).json() == {"system_prompt": "Hello"}
    assert client.get(path(slug="other")).status_code == 403
    ctx.is_org_admin = False
    assert client.get(path()).status_code == 403
    service.get_assistant_defaults.assert_called_once_with("orchard")
    ctx.is_system_admin = True
    assert client.get(path(slug="other")).status_code == 200


@pytest.mark.parametrize("route", ["assistant", "admin"])
def test_valid_documents_preserve_extensions_and_response_shapes(settings, route):
    client, ctx, service = settings
    body = {"llm": None, "system_prompt": "", "rag_placeholders": [], "my_plugin": [42]}
    result = client.put(path(route), json=body)
    assert result.status_code == 200
    saved = {"message": "saved", "assistant_defaults": body}
    assert result.json() == (saved if route == "assistant" else {"success": True, "assistant_defaults": saved})
    service.update_assistant_defaults.assert_called_once_with("orchard", body)
    if route == "assistant":
        wrapped = client.put(path(route), json={"assistant_defaults": body})
        assert wrapped.json() == saved


@pytest.mark.parametrize("route", ["admin", "assistant"])
@pytest.mark.parametrize("raw, reason", [
    (b"{", "valid JSON"), (b"[1]", "JSON object"), (b"null", "JSON object"),
    (b'{"llm": 10}', "llm"), (b'{"system_prompt":[]}', "system_prompt"),
    (b'{"rag_placeholders":[null]}', "rag_placeholders"),
    (b'{"rag_placeholders":"context"}', "rag_placeholders"), (b'{"x": NaN}', "valid JSON"),
])
def test_bad_documents_receive_clear_errors_without_writes(settings, route, raw, reason):
    client, ctx, service = settings
    result = client.put(path(route), content=raw, headers={"Content-Type": "application/json"})
    assert result.status_code == 400
    assert reason in result.json()["detail"]
    service.update_assistant_defaults.assert_not_called()
