"""Ordinary Creator workflow checks before splitting the router (#607)."""
import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from creator_interface import main
from lamb.auth_context import AuthContext, get_auth_context
from lamb.database_manager import LambDatabaseManager


@pytest.fixture
def school(tmp_path, monkeypatch):
    context = AuthContext(user={"id": 8, "email": "operator@example.invalid", "organization_id": 7},
                          token_payload={}, is_system_admin=True)
    path = tmp_path / "test.sqlite"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("""CREATE TABLE School_Creator_users (
            id INTEGER PRIMARY KEY, user_email TEXT, user_name TEXT, user_config TEXT,
            role TEXT, updated_at INTEGER, auth_provider TEXT)""")
        connection.execute("INSERT INTO School_Creator_users VALUES (4, 'test@example.invalid', 'A', '{}', 'user', 0, 'password')")

    db = Mock(spec=LambDatabaseManager, table_prefix="School_")
    db.get_connection.side_effect = lambda: sqlite3.connect(path)
    db.update_creator_user_role.side_effect = lambda *a, **kw: LambDatabaseManager.update_creator_user_role(db, *a, **kw)
    monkeypatch.setattr("lamb.database_manager.LambDatabaseManager", lambda: db)
    monkeypatch.setattr(main, "db_manager", db)
    monkeypatch.setattr(main, "NEWS_CACHE_DIR", tmp_path / "news")
    monkeypatch.setattr(main, "fetch_and_cache_news", AsyncMock(return_value=None))

    app = FastAPI()
    app.include_router(main.router, prefix="/creator")
    app.dependency_overrides[get_auth_context] = lambda: context
    with TestClient(app, headers={"Authorization": "Bearer fixture"}) as cli:
        yield cli, db, context


def test_role_for_a_deleted_account_is_missing(school):
    client, db, _ = school
    result = client.put("/creator/admin/users/9/update-role", json={"role": "admin"})
    assert result.status_code == 404, result.text
    db.update_creator_user_role.assert_not_called()


@pytest.mark.parametrize("timestamp", [None, "incomplete"])
def test_news_survives_an_interrupted_cache_write(school, timestamp):
    client, _, _ = school
    main.NEWS_CACHE_DIR.mkdir()
    main.get_cache_file_path("ca").write_text("Bon dia", encoding="utf-8")
    if timestamp is not None:
        main.get_cache_timestamp_path("ca").write_text(timestamp)
    response = client.get("/creator/news/ca")
    assert response.status_code == 200, response.text
    assert response.json()["content"] == "Bon dia"


def test_role_write_uses_the_local_database_only(school, monkeypatch):
    client, db, _ = school
    monkeypatch.setattr(main.httpx, "AsyncClient", Mock(side_effect=AssertionError("unexpected HTTP client")))
    for role in ("admin", "user"):
        result = client.put("/creator/admin/users/4/update-role", json={"role": role})
        assert result.status_code == 200, result.text
        assert result.json()["data"] == {"user_id": "4", "role": role}
        with closing(db.get_connection()) as connection:
            saved, updated = connection.execute("SELECT role, updated_at FROM School_Creator_users WHERE id=4").fetchone()
            assert saved == role and updated > 0


def test_an_lti_creator_cannot_become_global_administrator(school):
    client, db, _ = school
    with closing(db.get_connection()) as connection, connection:
        connection.execute("UPDATE School_Creator_users SET auth_provider='lti_creator' WHERE id=4")
    result = client.put("/creator/admin/users/4/update-role", json={"role": "admin"})
    assert result.status_code == 400 and "cannot be a global administrator" in result.text
    with closing(db.get_connection()) as connection:
        assert connection.execute("SELECT role FROM School_Creator_users WHERE id=4").fetchone() == ("user",)


@pytest.mark.parametrize("admin, target, role, status", [
    (True, "1", "user", 403),
    (True, "4", "member", 400),
    (True, "4", "", 400),
    (True, "missing", "user", 400),
    (False, "4", "admin", 403),
])
def test_role_validation_precedes_the_write(school, admin, target, role, status):
    client, db, context = school
    context.is_system_admin = admin
    result = client.put(f"/creator/admin/users/{target}/update-role", json={"role": role})
    assert result.status_code == status
    db.get_connection.assert_not_called()


def test_connection_error_is_distinct_from_a_missing_user(school):
    client, db, _ = school
    db.get_connection.side_effect = sqlite3.OperationalError("private diagnostic")
    result = client.put("/creator/admin/users/4/update-role", json={"role": "user"})
    assert result.status_code == 500
    assert "private diagnostic" not in result.text


def test_news_uses_the_requested_language_and_its_own_cache(school):
    client, _, _ = school
    assert main.write_to_cache("ca", "Bon dia")
    response = client.get("/creator/news/ca")
    assert response.status_code == 200 and response.json()["content"] == "Bon dia"
    main.fetch_and_cache_news.assert_not_called()
    assert client.get("/creator/news/eu").status_code == 404
    main.fetch_and_cache_news.assert_awaited_once_with("eu")
    main.fetch_and_cache_news.return_value = "Egun on"
    assert client.get("/creator/news/eu").json()["content"] == "Egun on"
    assert client.get("/creator/news/ca").json()["content"] == "Bon dia"


def test_late_news_replaces_the_old_article_when_available(school):
    client, _, _ = school
    assert main.write_to_cache("en", "old")
    main.get_cache_timestamp_path("en").write_text("0")
    assert client.get("/creator/news/en").json()["content"] == "old"
    main.fetch_and_cache_news.return_value = "new"
    assert client.get("/creator/news/en").json()["content"] == "new"


@pytest.mark.asyncio
async def test_background_refresh_continues_after_one_unavailable_language(school):
    main.fetch_and_cache_news.side_effect = [None, RuntimeError("offline"), "Bon dia", "Egun on"]
    await main.refresh_news_cache_background()
    assert [call.args[0] for call in main.fetch_and_cache_news.await_args_list] == ["en", "es", "ca", "eu"]


@pytest.mark.parametrize("found, created", [(False, False), (True, False), (True, True)])
def test_signup_uses_the_selected_organization(school, monkeypatch, found, created):
    client, db, _ = school
    creator = Mock()
    creator.create_user = AsyncMock(return_value=(
        {"success": True, "user_id": 19} if created else {"success": False, "error": "Already enrolled"}
    ))
    monkeypatch.setattr(main, "UserCreatorManager", lambda: creator)
    db.get_organization_by_signup_key.return_value = {"id": 7, "name": "Art", "slug": "art"} if found else None
    data = {"email": "art@example.invalid", "name": "Art", "password": "synthetic", "secret_key": "test-invitation"}
    response = client.post("/creator/signup", data=data)
    assert response.status_code == 200 and response.json()["success"] is created
    db.get_organization_by_signup_key.assert_called_once_with("test-invitation")
    if found:
        creator.create_user.assert_awaited_once_with(
            email=data["email"], name=data["name"], password=data["password"], organization_id=7
        )
    else:
        creator.create_user.assert_not_called()
    if created:
        db.assign_organization_role.assert_called_once_with(7, 19, "member")
    else:
        db.assign_organization_role.assert_not_called()


def test_both_profile_shapes_and_the_exported_handler_are_preserved(school, monkeypatch):
    client, _, context = school
    context.user["name"] = "Lee"
    context.organization = {"id": 7, "name": "Art"}
    monkeypatch.setattr(main, "publication_profile", lambda *_: {})
    summary = client.get("/creator/user/current")
    assert summary.json() == {"id": 8, "email": context.user["email"], "name": "Lee"}
    profile = client.get("/creator/me")
    assert profile.status_code == 200, profile.text
    assert profile.json()["data"]["user_id"] == 8
    assert profile.json()["data"]["organization"] == context.organization
    routes = {route.path: route for route in main.router.routes if hasattr(route, "path")}
    assert routes["/user/current"].endpoint is main.get_current_user
    assert routes["/me"].endpoint is not main.get_current_user
    assert routes["/me"].name == "get_current_user"
