"""Run Creator's Library routes, resolver and plugin policy up to the Library itself."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import config
from lamb.database_manager import LambDatabaseManager
from creator_interface import library_router as routes
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.library import plugins

PLUGINS = {
    "upload": "simple_import",
    "import-url": "url_import",
    "import-youtube": "youtube_transcript_import",
}
KEY = "allowed_import_plugins"


@pytest.fixture
def library(monkeypatch, tmp_path):
    plugins.discover()
    # Exercise persistent per-Creator checks on the real schema. Each case
    # gets its own database so test order cannot exhaust a shared allowance.
    monkeypatch.setattr(config, "LAMB_DB_PATH", str(tmp_path))
    monkeypatch.setattr(LambDatabaseManager, "_ready_databases", set())
    monkeypatch.setattr(LambDatabaseManager, "_system_org_initialized", True)
    monkeypatch.setenv("LAMB_LIBRARY_IMPORTS_PER_USER_MINUTE", "10")
    monkeypatch.setenv("LAMB_LIBRARY_IMPORTS_PER_ORG_HOUR", "100")
    local = LambDatabaseManager()
    cfg = {"server_url": "http://old.invalid", "api_token": "private-token",
           "external_service_keys": {"key": "private-key"}}
    org = {"id": 74, "config": {"setups": {"default": {"library": cfg}}}}
    user = {"email": "creator@example.invalid", "id": 5, "organization_id": org["id"]}
    db = Mock(table_prefix=local.table_prefix)
    db.get_connection.side_effect = local.get_connection
    db.get_library.return_value = {"id": "library", "organization_id": org["id"]}
    db.get_creator_user_by_email.return_value = user
    db.get_organization_by_id.return_value = org
    auth = SimpleNamespace(organization=org, user=user, is_system_admin=False,
                           require_library_access=Mock())
    monkeypatch.setattr(routes, "_db", db)
    monkeypatch.setattr("lamb.completions.org_config_resolver.LambDatabaseManager", lambda: db)

    async def library_call(operation, *args, **kwargs):
        if operation == "list_plugins":
            return {"plugins": [{"name": n, "description": n} for n in PLUGINS.values()]}
        # Provider keys stay out of the request. The job reads them when it starts.
        assert "private-" not in repr((args, kwargs))
        return {"item_id": "new-item"}

    request = AsyncMock(side_effect=library_call)
    monkeypatch.setattr(routes._client, "_call", request)
    app = FastAPI()
    app.include_router(routes.router, prefix="/libraries")
    app.dependency_overrides[routes.get_auth_context] = lambda: auth
    with TestClient(app, base_url="http://testserver/libraries/") as client:
        yield SimpleNamespace(api=client, cfg=cfg, db=db, auth=auth, request=request)


def submit(library, route, plugin=None):
    path = f"lib/{route}"
    fields = {} if plugin is None else {"plugin_name": plugin}
    if route == "upload":
        return library.api.post(path, data=fields, files={"file": ("sample.txt", b"sample")})
    key = "url" if route == "import-url" else "video_url"
    return library.api.post(path, json={key: "https://example.invalid", **fields})


@pytest.mark.parametrize("route", PLUGINS)
@pytest.mark.parametrize("policy", ["inherited", "blocked", "restricted"])
def test_enforce_same_policy_on_menu_and_every_default_import(library, route, policy):
    if policy == "blocked":
        library.cfg[KEY] = []
    elif policy == "restricted":
        library.cfg[KEY] = ["url_import", "offline_plugin"]
    enabled = library.cfg.get(KEY, list(PLUGINS.values()))
    expected = [n for n in PLUGINS.values() if n in enabled]
    response = library.api.get("plugins")
    assert response.status_code == 200 and "private-" not in response.text
    catalog = response.json()
    assert [p["name"] for p in catalog["plugins"]] == expected
    assert catalog["plugin_policy"] == policy
    library.db.get_library_item.return_value = None
    library.request.reset_mock()
    name = PLUGINS[route]
    result = submit(library, route)
    if name in expected:
        assert result.status_code == 200
        library.request.assert_awaited_once()
        assert name in library.request.await_args.args
        library.db.register_library_item.assert_called_once()
    else:
        assert result.status_code == 403
        assert name in result.json()["detail"] and KEY in result.json()["detail"]
        assert result.headers["X-LAMB-Error"] == "library_plugin_denied"
        assert "private-" not in result.text
        library.request.assert_not_awaited()
        library.db.register_library_item.assert_not_called()
        library.db.write_audit_log.assert_not_called()


@pytest.mark.parametrize("route", PLUGINS)
@pytest.mark.parametrize("name", ["other_import", "Simple_import", "simple_import_extra"])
def test_direct_selection_cannot_skip_the_policy(library, route, name):
    library.cfg[KEY] = ["simple_import"]
    response = submit(library, route, name)
    assert response.status_code == 403
    assert name in response.json()["detail"] and KEY in response.json()["detail"]
    library.request.assert_not_awaited()


@pytest.mark.parametrize("value", [None, "simple_import", {}, 12, [""], [None],
                                    ["simple_import", False], ["simple_import", "  "]])
def test_malformed_explicit_policy_blocks_imports(library, value):
    library.cfg[KEY] = value
    assert library.api.get("plugins").json() == {"plugins": [], "plugin_policy": "invalid"}
    assert submit(library, "upload").status_code == 403
    library.request.assert_not_awaited()


def test_resolve_again_after_menu_was_loaded(library):
    assert KEY not in OrganizationConfigResolver(library.auth.user["email"]).get_library_config()
    assert library.api.get("plugins").json()["plugins"]
    library.cfg[KEY] = []
    library.request.reset_mock()
    assert submit(library, "upload").status_code == 403
    assert submit(library, "import-url").status_code == 403
    library.request.assert_not_awaited()
    library.cfg.pop(KEY)
    assert submit(library, "upload").status_code == 200


def test_reject_before_reading_upload(library):
    library.cfg[KEY] = []
    upload = Mock()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes._client.import_file("lib", upload, "simple_import", "Document",
                                              creator_user=library.auth.user))
    assert exc.value.status_code == 403
    assert not upload.mock_calls
    library.request.assert_not_awaited()


@pytest.mark.parametrize("email", [None, "", "   "])
def test_unresolved_creator_cannot_inherit_the_system_library(library, email):
    library.auth.user["email"] = email
    assert submit(library, "upload").status_code == 403
    library.request.assert_not_awaited()


def test_unsafe_plugin_text_never_echoed(library):
    library.cfg[KEY] = []
    response = submit(library, "import-url", "https://private-token.invalid\nmore")
    assert response.status_code == 403 and "private-token" not in response.text
    library.request.assert_not_awaited()


@pytest.mark.parametrize("name, converter", [("notes.md", "simple_import"), ("Page.HTML", "simple_import"),
                                             ("handbook.docx", "markitdown_import"), ("scan.pdf", "markitdown_import")])
def test_a_file_without_a_chosen_converter_gets_the_one_for_its_type(library, monkeypatch, name, converter):
    store = AsyncMock(return_value={"item_id": "one"})
    monkeypatch.setattr(routes, "store_file", store)
    assert library.api.post("lib/upload", files={"file": (name, b"text")}).status_code == 200
    assert store.await_args.args[3] == converter
