"""The four Library entry points consume the same two rolling limits."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import logging
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from creator_interface import library_router as routes
from lamb import library_import_limit as limits
from lamb.migrations import MigrationRunner

USER = "LAMB_LIBRARY_IMPORTS_PER_USER_MINUTE"
SCHOOL = "LAMB_LIBRARY_IMPORTS_PER_ORG_HOUR"
ROUTES = ["lib/upload", "lib/import-url", "lib/import-youtube", "import"]


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "test.db"
    db = Mock(table_prefix="school_")
    db.get_connection.side_effect = lambda: sqlite3.connect(path)
    db.get_library.return_value = {"id": "lib", "organization_id": 8}
    with closing(db.get_connection()) as connection, connection:
        MigrationRunner(db)._migration_56(connection.cursor())
    return db


@pytest.fixture
def school(monkeypatch, database):
    monkeypatch.delenv(USER, raising=False)
    monkeypatch.delenv(SCHOOL, raising=False)
    monkeypatch.setattr(routes, "_db", database)
    client = AsyncMock()
    for operation in ("import_file", "import_url", "import_youtube", "import_library_zip"):
        getattr(client, operation).return_value = {"accepted": True}
    client.get_plugins.return_value = {"plugins": []}
    monkeypatch.setattr(routes, "_client", client)
    monkeypatch.setattr(routes, "_resolve_api_keys", lambda _: {})
    auth = SimpleNamespace(organization={"id": 8}, user={"email": "teacher@example.invalid", "id": 3},
                           is_system_admin=False, is_org_admin=True, require_library_access=Mock())
    app = FastAPI()
    app.include_router(routes.router, prefix="/libraries")
    app.dependency_overrides[routes.get_auth_context] = lambda: auth
    with TestClient(app) as api:
        yield SimpleNamespace(api=api, auth=auth, db=database, manager=client)


def submit(school, route="lib/upload"):
    path = "/libraries/" + route
    if route in ("lib/upload", "import"):
        return school.api.post(path, files={"file": ("sample.zip", b"fixture")})
    field = "url" if route == "lib/import-url" else "video_url"
    return school.api.post(path, json={field: "https://example.invalid/synthetic"})


@pytest.mark.parametrize("route", ROUTES)
def test_eleventh_request_waits_before_any_manager_call(school, route, caplog):
    for index in range(10):
        assert submit(school, ROUTES[index % 4]).status_code == 200
    school.manager.reset_mock()
    with caplog.at_level(logging.WARNING):
        result = submit(school, route)
    assert result.status_code == 429
    assert 1 <= int(result.headers["Retry-After"]) <= 60
    assert result.headers["X-LAMB-Error"] == "library_import_limit"
    assert "user=3" in caplog.text and "org=8" in caplog.text
    assert route.split("/")[-1] in caplog.text
    assert "teacher@example.invalid" not in caplog.text
    assert "sample.zip" not in caplog.text
    assert not school.manager.mock_calls
    assert school.api.get("/libraries/plugins").status_code == 200


def timestamps(db):
    with closing(db.get_connection()) as connection:
        return connection.execute(
            "SELECT user_id, organization_id, at_ms FROM school_library_imports ORDER BY at_ms"
        ).fetchall()


def test_windows_expire_at_exact_boundaries_and_use_the_longer_wait(school, monkeypatch):
    stamp = 5_000_000
    monkeypatch.setattr(limits, "_clock_ms", lambda: stamp)
    monkeypatch.setenv(USER, "1")
    monkeypatch.setenv(SCHOOL, "2")
    assert submit(school).status_code == 200
    stamp += 59_999
    assert submit(school).headers["Retry-After"] == "1"
    stamp += 1
    assert submit(school, "lib/import-url").status_code == 200
    assert submit(school).headers["Retry-After"] == "3540"
    stamp += 3_539_500
    assert submit(school, "import").headers["Retry-After"] == "1"
    stamp += 500
    assert submit(school).status_code == 200
    assert timestamps(school.db) == [(3, 8, 5_060_000), (3, 8, 8_600_000)]


def test_organization_scope_and_admin_exemption(school, monkeypatch):
    monkeypatch.setenv(SCHOOL, "2")
    assert submit(school).status_code == 200
    school.auth.user["id"] = 4
    assert submit(school, "lib/import-youtube").status_code == 200
    school.auth.user["id"] = 5
    assert submit(school, "import").status_code == 429
    school.auth.is_system_admin = True
    for route in ROUTES:
        assert submit(school, route).status_code == 200
    assert len(timestamps(school.db)) == 2
    school.auth.is_system_admin = False
    school.auth.organization["id"] = 9
    assert submit(school, "import").status_code == 200


def test_failed_access_check_does_not_spend_quota(school):
    school.auth.require_library_access.side_effect = HTTPException(404)
    for route in ROUTES[:3]:
        assert submit(school, route).status_code == 404
    assert not timestamps(school.db)


def test_failed_upstream_attempt_counts_and_rejection_does_not_extend_window(school, monkeypatch):
    stamp = 5_000_000
    monkeypatch.setattr(limits, "_clock_ms", lambda: stamp)
    monkeypatch.setenv(USER, "1")
    school.manager.import_url.side_effect = HTTPException(502)
    assert submit(school, "lib/import-url").status_code == 502
    stamp += 50_000
    assert submit(school).headers["Retry-After"] == "10"
    stamp += 10_000
    assert submit(school).status_code == 200
    assert len(timestamps(school.db)) == 2


def test_operator_reducing_threshold_keeps_recent_admissions(database, monkeypatch):
    stamp = 5_000_000
    monkeypatch.setattr(limits, "_clock_ms", lambda: stamp)
    monkeypatch.setenv(USER, "3")
    for _ in range(3):
        assert limits.reserve(database, 1, 5) == 0
        stamp += 1000
    monkeypatch.setenv(USER, "1")
    assert limits.reserve(database, 1, 5) == 59


@pytest.mark.parametrize("value", ["not-a-count", "0", "-1", "", str(2**64)])
def test_bad_limit_configuration_uses_the_default(school, monkeypatch, value):
    monkeypatch.setenv(USER, value)
    for _ in range(10):
        assert limits.reserve(school.db, 1, 2) == 0
    assert limits.reserve(school.db, 1, 2) > 0


@pytest.mark.parametrize("one_user", [True, False])
def test_concurrent_requests_cannot_overspend_the_last_slot(database, monkeypatch, one_user):
    monkeypatch.setenv(USER, "3" if one_user else "100")
    monkeypatch.setenv(SCHOOL, "100" if one_user else "3")
    monkeypatch.setattr(limits, "_clock_ms", lambda: 5_000_000)
    with ThreadPoolExecutor(max_workers=8) as pool:
        waits = list(pool.map(lambda i: limits.reserve(database, 3 if one_user else i + 1, 4), range(32)))
    assert waits.count(0) == 3
    assert waits.count(60 if one_user else 3600) == 29
    assert len(timestamps(database)) == 3


def test_unavailable_limit_store_never_forwards_to_library_manager(school):
    school.db.get_connection.side_effect = lambda: None
    response = submit(school, "import")
    assert response.status_code == 503
    assert not school.manager.mock_calls


def test_schema_is_prefixed_reentrant_and_stores_only_counts_inputs(database, monkeypatch):
    monkeypatch.setenv(USER, "1")
    assert limits.reserve(database, 7, 8) == 0
    with closing(database.get_connection()) as connection, connection:
        MigrationRunner(database)._migration_56(connection.cursor())
        assert not connection.execute("PRAGMA table_info(library_imports)").fetchall()
        columns = connection.execute("PRAGMA table_info(school_library_imports)").fetchall()
        assert {field[1] for field in columns} == {"user_id", "organization_id", "at_ms"}
    assert limits.reserve(database, 7, 8) > 0
