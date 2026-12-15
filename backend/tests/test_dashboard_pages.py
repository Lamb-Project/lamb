"""Course dashboard pages. Participant totals and access rows use the same learner filter."""
import sqlite3
from types import MethodType, SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lamb import lti_router
from lamb.database_manager import LambDatabaseManager
from lamb.lti_activity_manager import LtiActivityManager


@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    file = tmp_path / "course.db"
    with sqlite3.connect(file) as db:
        db.execute("""CREATE TABLE course_lti_activity_users (
            id INTEGER PRIMARY KEY, activity_id INTEGER, user_name TEXT, user_display_name TEXT,
            is_instructor INTEGER, created_at INTEGER, last_access_at INTEGER, access_count INTEGER)""")
        db.executemany("INSERT INTO course_lti_activity_users VALUES (?,?,?,?,?,?,?,?)", [
            (i, 1, f"account-{i}", f"Participant {i}", int(i in [2, 31]), 100, None, 2)
            for i in reversed(range(1, 46))
        ] + [(46, 2, "other", "Other course", 0, 100, 120, 1)])
    activity = {"id": 1, "activity_type": "chat", "identify_chat_originator": True}
    statements = []

    def connection():
        conn = sqlite3.connect(file)
        conn.set_trace_callback(statements.append)
        return conn

    store = SimpleNamespace(table_prefix="course_", get_connection=connection,
                            get_lti_activity_by_resource_link=lambda resource: activity)
    store.get_activity_students = MethodType(LambDatabaseManager.get_activity_students, store)
    manager = SimpleNamespace(db_manager=store)
    manager.get_dashboard_students = MethodType(LtiActivityManager.get_dashboard_students, manager)
    monkeypatch.setattr(lti_router, "manager", manager)
    monkeypatch.setattr(lti_router, "db_manager", store)
    monkeypatch.setattr(lti_router, "_validate_lti_jwt",
                        lambda token, role: {"lti_resource_link_id": "lab"} if token == "test" else None)
    app = FastAPI()
    app.include_router(lti_router.router, prefix="/course")
    client = TestClient(app)

    def get(kind="students", **kwargs):
        params = {"resource_link_id": "lab", "token": "test", **kwargs}
        return client.get("/course/dashboard/" + kind, params=params)

    return SimpleNamespace(get=get, store=store, file=file, statements=statements, activity=activity)


def test_students_use_the_dashboard_learner_total_and_stable_pages(dashboard):
    names = []
    for page, size in enumerate([20, 20, 3, 0], 1):
        response = dashboard.get(page=page)
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 43
        assert len(data["students"]) == size
        names.extend(row["name"] for row in data["students"])
    assert names == [f"Participant {i}" for i in range(1, 46) if i not in (2, 31)]
    first = dashboard.get(per_page=1).json()["students"][0]
    assert first["first_access"] == first["last_access"] == 100
    assert first["access_count"] == 2


def test_anonymous_activity_returns_only_the_count_without_reading_names(dashboard):
    dashboard.activity["identify_chat_originator"] = False
    assert dashboard.get().json() == {"total": 43, "students": []}
    queries = [q.lower() for q in dashboard.statements if "select" in q.lower()]
    assert len(queries) == 1 and "count(" in queries[0]
    assert "user_name" not in queries[0] and "user_display_name" not in queries[0]


@pytest.mark.parametrize("kind", ["students", "chats"])
@pytest.mark.parametrize("args", [{"page": 0}, {"per_page": 0}, {"per_page": 101}, {"page": 10**21}])
def test_both_list_endpoints_reject_bad_paging(dashboard, kind, args):
    assert dashboard.get(kind, **args).status_code == 422


def test_an_unavailable_access_log_does_not_claim_there_are_no_students(dashboard):
    with sqlite3.connect(dashboard.file) as db:
        db.execute("ALTER TABLE course_lti_activity_users RENAME TO paused")
    assert dashboard.get().status_code == 503
    dashboard.store.get_connection = lambda: None
    assert dashboard.get().status_code == 503


def test_missing_session_or_wrong_course_does_not_read_participants(dashboard):
    assert dashboard.get(token="").status_code == 403
    assert dashboard.get(resource_link_id="other").status_code == 403
    assert not dashboard.statements
