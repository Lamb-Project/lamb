"""An admin viewing another organization must see that organization's Library permissions."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from creator_interface import library_manager_client as manager, organization_router as routes

PATH = "/org-admin/settings/library-plugins"


def org(number, slug, names):
    return {"id": number, "slug": slug, "config": {"setups": {"default": {"library": {
        "api_token": f"token-{number}", "server_url": f"https://{slug}.invalid",
        "external_service_keys": {"key": "private-key"}, "allowed_import_plugins": names,
    }}}}}


@pytest.fixture
def admin(monkeypatch):
    own = org(1, "own", [])
    school = org(5, "school", ["simple_import", "disabled"])
    db = Mock()
    db.get_organization_by_slug.side_effect = {"own": own, "school": school}.get
    db.get_organization_by_id.side_effect = {1: own, 5: school}.get
    auth = SimpleNamespace(organization=own, is_system_admin=False, is_org_admin=True,
                           user={"email": "admin@example.invalid"}, organization_role="owner")
    request = AsyncMock(return_value={"plugins": [
        {"name": "simple_import", "parameters": [{"key": "private-key"}]}, {"name": "url_import"}
    ]})
    monkeypatch.setattr(manager, "LAMB_LIBRARY_SERVER_ENABLE", "ENABLE")
    monkeypatch.setattr(manager.LibraryManagerClient, "_request", request)
    monkeypatch.setattr(routes, "db_manager", db)
    monkeypatch.setattr(routes, "_build_auth_context", lambda token: auth)
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app, headers={"Authorization": "Bearer synthetic"}) as api:
        yield SimpleNamespace(api=api, request=request, auth=auth, own=own, school=school)


@pytest.mark.parametrize("target", ["", "?org=own"])
def test_own_org_cannot_use_plugins(admin, target):
    response = admin.api.get(PATH + target)
    assert response.status_code == 200
    assert response.json() == {"plugins": [], "plugin_policy": "blocked"}
    admin.request.assert_not_awaited()


def test_platform_admin_sees_only_selected_organizations_enabled_names(admin):
    admin.auth.is_system_admin = True
    response = admin.api.get(PATH + "?org=school")
    assert response.status_code == 200
    assert response.json() == {"plugins": ["simple_import"], "plugin_policy": "restricted"}
    assert admin.request.await_args.args[2]["token"] == "token-5"
    assert admin.request.await_args.args[2]["url"] == "https://school.invalid"
    assert admin.api.get(PATH + "?org=own").json()["plugins"] == []
    admin.request.assert_awaited_once()


@pytest.mark.parametrize("is_admin, target, status", [
    (True, "school", 403), (False, "own", 403), (True, "missing", 404)
])
def test_prevent_cross_organization_and_creator_lookups(admin, is_admin, target, status):
    admin.auth.is_org_admin = is_admin
    assert admin.api.get(PATH + "?org=" + target).status_code == status
    admin.request.assert_not_awaited()


def test_no_fallback_to_callers_manager_when_target_is_unconfigured(admin):
    admin.auth.is_system_admin = True
    admin.school["config"] = {}
    assert admin.api.get(PATH + "?org=school").status_code == 503
    admin.request.assert_not_awaited()


def test_never_return_upstream_secrets_on_manager_error(admin):
    admin.auth.is_system_admin = True
    admin.request.side_effect = HTTPException(status_code=401, detail="token-5 private-key")
    response = admin.api.get(PATH + "?org=school")
    assert response.status_code == 502
    assert "private-key" not in response.text and "token-5" not in response.text


@pytest.mark.parametrize("names", [None, {}, "simple_import", [{}], [{"name": " "}], [{"name": {"api_key": "private"}}]])
def test_invalid_catalog_is_not_returned(admin, names):
    admin.auth.is_system_admin = True
    admin.request.return_value = {"plugins": names}
    response = admin.api.get(PATH + "?org=school")
    assert response.status_code == 502 and "private" not in response.text


def test_disabled_service_makes_no_manager_call(admin, monkeypatch):
    monkeypatch.setattr(manager, "LAMB_LIBRARY_SERVER_ENABLE", "DISABLE")
    assert admin.api.get(PATH).status_code == 503
    admin.request.assert_not_awaited()
