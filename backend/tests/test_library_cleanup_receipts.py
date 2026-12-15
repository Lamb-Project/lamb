"""An authorized removal can outlive its Library row and the original request."""
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from creator_interface import library_router as routes
from lamb.database_manager import LambDatabaseManager

TICKET = "c368a2e8-9333-48ff-b78d-88ca2526a128"


@pytest.fixture
def library(tmp_path, monkeypatch):
    db = object.__new__(LambDatabaseManager)
    db.table_prefix = "campus_"
    db.get_connection = lambda: sqlite3.connect(tmp_path / "test.db")
    with closing(db.get_connection()) as conn, conn:
        conn.executescript("""
            CREATE TABLE campus_libraries(id TEXT PRIMARY KEY);
            CREATE TABLE campus_library_items(id TEXT PRIMARY KEY);
            CREATE TABLE campus_audit_log(
                id INTEGER PRIMARY KEY AUTOINCREMENT, organization_id INTEGER NOT NULL,
                actor_user_id INTEGER, action TEXT, target_type TEXT, target_id TEXT,
                details TEXT, created_at INTEGER, actor_lti_user_id TEXT
            );
            INSERT INTO campus_libraries VALUES ('science');
            INSERT INTO campus_library_items VALUES ('reading');
        """)
    auth = SimpleNamespace(organization={"id": 7}, user={"id": 2, "email": "t@example.invalid"},
                           require_library_access=Mock())
    manager = AsyncMock(return_value={"cleanup_status": "pending", "cleanup_id": TICKET})
    monkeypatch.setattr(routes, "_db", db)
    monkeypatch.setattr(routes._client, "_request", manager)
    monkeypatch.setattr(routes._client, "_get_library_config", Mock(return_value={}))
    app = FastAPI()
    app.include_router(routes.router, prefix="/libraries")
    app.dependency_overrides[routes.get_auth_context] = lambda: auth
    with TestClient(app) as api:
        yield SimpleNamespace(api=api, manager=manager, db=db, auth=auth)


@pytest.mark.parametrize("target,table", [
    ("science", "libraries"),
    ("science/items/reading", "library_items"),
])
def test_follow_own_deletion_after_library_or_item_has_gone(library, target, table):
    response = library.api.delete("/libraries/" + target)
    assert response.status_code == 200 and TICKET not in response.text
    data = response.json()
    assert data["cleanup_status"] == "pending" and data["cleanup_receipt"] == 1
    library.auth.require_library_access.assert_called_once_with("science", level="owner")
    with closing(library.db.get_connection()) as db:
        assert db.execute("SELECT COUNT(*) FROM campus_" + table).fetchone()[0] == 0
        row = db.execute("SELECT details FROM campus_audit_log").fetchone()
        assert json.loads(row[0])["cleanup_id"] == TICKET
    for status in ("pending", "retrying", "complete"):
        library.manager.return_value = {"status": status, "private": "do not reveal"}
        result = library.api.get("/libraries/cleanup/1")
        assert result.status_code == 200 and result.json() == {"status": status}
        assert library.manager.await_args.args[:2] == ("GET", f"/libraries/cleanup/{TICKET}")


@pytest.mark.parametrize("field", ["user", "organization"])
def test_other_creators_and_other_organizations_never_query_manager(library, field):
    assert library.api.delete("/libraries/science").status_code == 200
    getattr(library.auth, field)["id"] += 1
    library.manager.reset_mock()
    response = library.api.get("/libraries/cleanup/1")
    assert response.status_code == 404
    library.manager.assert_not_awaited()


@pytest.mark.parametrize("action,details", [
    ("library.create", {"cleanup_id": TICKET}),
    ("library.delete", {"cleanup_id": "invalid"}),
    ("library.delete_item", []),
    ("library.delete", {}),
])
def test_unrelated_or_incomplete_audits_cannot_create_a_manager_request(library, action, details):
    library.db.write_audit_log(7, 2, action, "library", "science", details)
    assert library.api.get("/libraries/cleanup/1").status_code == 404
    library.manager.assert_not_awaited()


@pytest.mark.parametrize("payload", [
    {"message":"removed"}, {}, {"cleanup_status":"complete","cleanup_id":TICKET},
])
def test_pre_queue_and_immediate_deletion_keep_legacy_response(library, payload):
    library.manager.return_value = payload
    result = library.api.delete("/libraries/science")
    assert result.status_code == 200
    assert result.json() == {"message":"Library science deleted."}


def test_missing_receipt_never_claims_disk_cleanup_is_complete(library, monkeypatch):
    monkeypatch.setattr(library.db, "write_audit_log", lambda **kwargs: None)
    response = library.api.delete("/libraries/science")
    assert response.status_code == 200 and response.json()["cleanup_status"] == "pending"
    assert "cleanup_receipt" not in response.json() and TICKET not in response.text


def test_unknown_manager_reply_does_not_claim_completion(library):
    library.api.delete("/libraries/science")
    library.manager.return_value = {"status": "unexpected", "private": "internal trace"}
    result = library.api.get("/libraries/cleanup/1")
    assert result.status_code == 502 and "internal trace" not in result.text
    library.manager.side_effect = HTTPException(404, "private details")
    result = library.api.get("/libraries/cleanup/1")
    assert result.status_code == 404 and "private details" not in result.text


def test_failed_delete_keeps_the_library_and_has_no_receipt(library):
    library.manager.side_effect = HTTPException(503)
    response = library.api.delete("/libraries/science")
    assert response.status_code == 502
    with closing(library.db.get_connection()) as db:
        assert db.execute("SELECT COUNT(*) FROM campus_libraries").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM campus_audit_log").fetchone()[0] == 0

@pytest.mark.parametrize("target", ["science","science/items/reading"])
def test_failed_owner_check_precedes_manager_and_receipt(library, target):
    library.auth.require_library_access.side_effect = HTTPException(403)
    assert library.api.delete("/libraries/" + target).status_code == 403
    library.manager.assert_not_awaited()
    with closing(library.db.get_connection()) as db:
        assert db.execute("SELECT COUNT(*) FROM campus_audit_log").fetchone()[0] == 0


def test_receipt_limits_and_unavailable_audit_store(library, monkeypatch):
    for receipt in ("0", "-1", str(2**63), "invalid"):
        assert library.api.get("/libraries/cleanup/" + receipt).status_code == 422
    monkeypatch.setattr(library.db, "get_connection", lambda: None)
    assert library.api.get("/libraries/cleanup/1").status_code == 503
    library.manager.assert_not_awaited()


def test_retry_if_local_removal_could_not_be_recorded(library, monkeypatch):
    monkeypatch.setattr(library.db,"delete_library",lambda *_:False)
    response = library.api.delete("/libraries/science")
    assert response.status_code == 503
    assert "cleanup_receipt" not in response.json()
