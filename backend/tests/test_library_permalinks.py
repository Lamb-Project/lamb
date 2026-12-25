"""The links an item advertises stay readable, and only to those with access to its Library."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from fastapi.testclient import TestClient

from creator_interface import library_router as routes


@pytest.fixture
def library(monkeypatch):
    creator = {"email": "teacher@example.invalid"}
    auth = SimpleNamespace(organization={"id": 8}, user=creator, require_library_access=Mock())
    manager = AsyncMock(return_value=Response("Reading", media_type="text/markdown"))
    monkeypatch.setattr(routes._client, "_call", manager)
    entry = Mock(return_value={"organization_id": 8})
    monkeypatch.setattr(routes._db, "get_library", entry)
    app = FastAPI()
    app.include_router(routes.permalink_proxy_router)
    app.dependency_overrides[routes.get_auth_context] = lambda: auth
    with TestClient(app) as api:
        yield SimpleNamespace(api=api, auth=auth, manager=manager, entry=entry)


@pytest.mark.parametrize(("path", "subpath"), [
    ("content/full.md", "content/full.md"),
    ("content", "content"),
    ("content/pages/page_001.md", "content/pages/page_001.md"),
    ("content/images/full.md", "content/images/full.md"),
    ("original/full.md", "original/full.md"),
    ("original/Maig%20%233%3F%20%25.txt", "original/Maig #3? %.txt"),
])
def test_link_names_the_advertised_resource(library, path, subpath):
    response = library.api.get("/docs/8/lib/item/" + path)
    assert response.status_code == 200 and response.text == "Reading"
    assert response.headers["content-type"].startswith("text/markdown")
    library.auth.require_library_access.assert_called_once_with("lib", level="any")
    library.manager.assert_awaited_once_with("read", "lib", "item", subpath)


@pytest.mark.parametrize("reason", ["organization", "library", "membership"])
def test_cross_organization_and_inaccessible_links_read_nothing(library, reason):
    if reason == "organization":
        library.auth.organization = {"id": 9}
    elif reason == "library":
        library.entry.return_value = {"organization_id": 9}
    else:
        library.auth.require_library_access.side_effect = HTTPException(status_code=403)
    result = library.api.get("/docs/8/lib/item/content/full.md")
    assert result.status_code == (403 if reason == "membership" else 404)
    library.manager.assert_not_awaited()
