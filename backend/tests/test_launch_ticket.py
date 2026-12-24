"""Cross-tool invariants of the one-use transfer, independent of LMS protocol."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest

from lamb import launch_ticket
from tests.test_migration_runner import Db


@pytest.fixture
def db(tmp_path):
    manager = Db(tmp_path / "course.db")
    with manager.get_connection() as conn:
        launch_ticket.migrate(conn.cursor(), manager.table_prefix)
    return manager


@pytest.mark.parametrize("purpose,view", [
    ("chat", ""), ("file_evaluation", "tab"), ("llm_access:manage", ""), ("llm_access:student", ""),
])
def test_one_destination_one_winner(db, purpose, view):
    claims = {"activity_id": 12, "user": "person"}
    ticket = launch_ticket.issue(db, purpose, 12, claims, view_id=view)
    for wrong in {"chat", "file_evaluation", "llm_access:manage", "llm_access:student"} - {purpose}:
        assert launch_ticket.redeem(db, wrong, ticket, activity_id=12, view_id=view) is None
    assert launch_ticket.redeem(db, purpose, ticket, activity_id=13, view_id=view) is None
    assert launch_ticket.redeem(db, purpose, ticket, activity_id=12, view_id="other") is None
    ready = Barrier(2)

    def open_page():
        ready.wait(timeout=10)
        return launch_ticket.redeem(db, purpose, ticket, activity_id=12, view_id=view)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(open_page) for _ in range(2)]
        answers = [f.result() for f in results]
    assert answers.count(claims) == answers.count(None) == 1
    assert launch_ticket.redeem(db, purpose, ticket, activity_id=12, view_id=view) is None


def test_expiry_never_outlives_session_or_chat_click_window(db, monkeypatch):
    now = 100
    monkeypatch.setattr(launch_ticket, "time", SimpleNamespace(time=lambda: now))
    short = launch_ticket.issue(db, "file_evaluation", 5, {"exp": now + 5})
    chat = launch_ticket.issue(db, "chat", 5, {"participant": 9}, lifetime=120)
    last = launch_ticket.issue(db, "chat", 5, {"participant": 9}, lifetime=120)
    now += 5
    assert launch_ticket.redeem(db, "file_evaluation", short, activity_id=5) is None
    now += 114
    assert launch_ticket.redeem(db, "chat", chat, activity_id=5) == {"participant": 9}
    now += 1
    assert launch_ticket.redeem(db, "chat", last, activity_id=5) is None


@pytest.mark.parametrize("role", [True, False])
def test_assessment_destination_must_match_the_launch_role(db, role):
    from fastapi import HTTPException
    from lamb import auth
    from lamb.modules.file_evaluation.launch import page_url

    token = auth.create_token({"lti_type": "file_eval", "is_instructor": role, "lti_activity_id": 12})
    with pytest.raises(HTTPException) as error:
        page_url(db, "", 12, token, instructor=not role)
    assert error.value.status_code == 403
    with db.get_connection() as conn:
        assert not conn.execute("SELECT digest FROM T_launch_tickets").fetchone()
