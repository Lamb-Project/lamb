"""Teachers read their activity's conversations in Creator and LEGATUS (access design of 13 December 2026).

Decisions 11, 13, 14 and 37, and Juanan's finding of the same day: a second instructor of the
course, with a Creator account and the assistant shared, read the conversations on the LTI
dashboard and was refused by LEGATUS. Now the activity's instructor reads that activity's
conversations in Creator too, whoever owns the assistant; never those of another course that
uses the same assistant, nor the owner's own Creator chats; and the access lapses 180 days
after the last entry into the activity as instructor.
"""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from lamb import access_keys, auth as lamb_auth, conversations, teacher_access
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant
from lamb.lti_activity_manager import LtiActivityManager


@pytest.fixture(scope="module")
def place():
    import main
    db = LambDatabaseManager()
    p = db.table_prefix
    tag = uuid.uuid4().hex[:8]
    org = db.create_organization(f"teach-{tag}", "Teaching", config={"features": {}})
    people = {}
    for name in ("owner", "second", "colleague"):
        email = f"{name}-{tag}@example.invalid"
        db.create_creator_user(user_email=email, user_name=name, password="a-password-0123456789", organization_id=org)
        user = db.get_creator_user_by_email(email)
        people[name] = (user, {"Authorization": "Bearer " + lamb_auth.create_token(
            {"sub": str(user["id"]), "email": email, "role": "user"})})
    owner = people["owner"][0]
    tutor = db.add_assistant(Assistant(name=f"Tutor-{tag}", organization_id=org, owner=owner["email"], api_callback="{}",
                                       description="", system_prompt="Teach.", prompt_template="{user_input}",
                                       pre_retrieval_endpoint="", post_retrieval_endpoint="", RAG_endpoint="",
                                       RAG_Top_k=0, RAG_collections=""))
    db.share_assistant(tutor, people["second"][0]["id"], owner["id"])
    courses = {}
    for course in ("first course", "second course"):
        activity = LtiActivityManager().configure_activity(f"{course}-{tag}", org, [tutor], owner["email"],
                                                           activity_name=course, chat_visibility_enabled=True)
        uid = db.create_lti_activity_user(activity["id"], f"{course}-student-{tag}@lti.invalid", user_name="ana",
                                          user_display_name="Ana Student", lms_user_id=f"lms-{course}")
        with closing(db.get_connection()) as c, c:
            cid = conversations.new(c, p, access_keys.for_activity(db, activity["id"]), tutor)
            c.execute(f"UPDATE {p}conversations SET chat=? WHERE id=?", (json.dumps({"history": {"currentId": "q", "messages": {
                "q": {"id": "q", "role": "user", "content": f"A question in the {course}", "parentId": None, "childrenIds": []}}}}), cid))
            c.execute(f"INSERT INTO {p}activity_conversations VALUES (?,?,?,0,?)", (cid, uid, course, int(time.time())))
        courses[course] = (activity, cid)
    # The second instructor entered the first course from the LMS as instructor.
    with closing(db.get_connection()) as c, c:
        c.execute(f"INSERT OR REPLACE INTO {p}activity_instructors VALUES (?,?,?)",
                  (courses["first course"][0]["id"], people["second"][0]["id"], int(time.time())))
    creator_chat = "creator-" + uuid.uuid4().hex
    db.create_lamb_chat(creator_chat, owner["id"], tutor)
    return {"db": db, "client": TestClient(main.app, raise_server_exceptions=False), "people": people,
            "tutor": tutor, "courses": courses, "creator_chat": creator_chat}


def listed(place, who):
    answer = place["client"].get(f"/creator/analytics/assistant/{place['tutor']}/chats?per_page=100", headers=place["people"][who][1])
    return answer.status_code, ({c["id"] for c in answer.json()["chats"]} if answer.status_code == 200 else set())


def test_the_second_instructor_reads_that_course_and_nothing_else(place):
    status, ids = listed(place, "second")
    first, second = place["courses"]["first course"][1], place["courses"]["second course"][1]
    assert status == 200
    assert first in ids and second not in ids and place["creator_chat"] not in ids
    detail = place["client"].get(f"/creator/analytics/assistant/{place['tutor']}/chats/{first}", headers=place["people"]["second"][1])
    assert detail.status_code == 200 and "A question in the first course" in detail.text
    assert "Ana Student" not in detail.text            # confidential by default: no author
    for other in (second, place["creator_chat"]):
        refused = place["client"].get(f"/creator/analytics/assistant/{place['tutor']}/chats/{other}", headers=place["people"]["second"][1])
        assert refused.status_code == 404


def test_imported_history_follows_the_activity_even_with_two_assistant_owners(place, tmp_path):
    """Two assistant reports, one confidential transcript, no new readers."""
    db, client, people = place["db"], place["client"], place["people"]
    p, tag = db.table_prefix, uuid.uuid4().hex[:8]
    teacher, headers = people["second"]
    org = teacher["organization_id"]
    tutors = {}
    for who in ("owner", "colleague"):
        owner = people[who][0]
        aid = db.add_assistant(Assistant(
            name=f"{who}-{tag}", organization_id=org, owner=owner["email"], api_callback="{}",
            description="", system_prompt="Teach.", prompt_template="{user_input}",
            pre_retrieval_endpoint="", post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=0, RAG_collections="",
        ))
        db.share_assistant(aid, teacher["id"], owner["id"])
        tutors[who] = aid
    activity = LtiActivityManager().configure_activity(
        f"joint-{tag}", org, list(tutors.values()), teacher["email"],
        activity_name="Joint seminar", chat_visibility_enabled=True,
    )
    uid = db.create_lti_activity_user(
        activity["id"], f"student-{tag}@lti.invalid", user_name="learner",
        user_display_name="Confidential Learner", lms_user_id=f"learner-{tag}",
    )
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {p}lti_activity_users SET owi_user_id=? WHERE id=?", (tag, uid))

    old = tmp_path / "webui.db"
    first, last = [f"lamb_assistant.{aid}" for aid in tutors.values()]
    messages = {
        "q": dict(id="q", parentId=None, childrenIds=["a"], role="user", content="First question"),
        "a": dict(id="a", parentId="q", childrenIds=["r"], role="assistant", model=first, content="First answer"),
        "r": dict(id="r", parentId="a", childrenIds=["b"], role="user", content="Second question"),
        "b": dict(id="b", parentId="r", childrenIds=[], role="assistant", model=last, content="Second answer"),
    }
    chat = {"models": [first, last], "history": {"currentId": "b", "messages": messages}}
    with closing(sqlite3.connect(old)) as c, c:
        c.execute("CREATE TABLE chat(id TEXT PRIMARY KEY, user_id, title, chat, archived, created_at, updated_at)")
        c.execute("INSERT INTO chat VALUES (?,?,?,?,0,100,101)", (tag, tag, "Seminar", json.dumps(chat)))
    script = Path(__file__).resolve().parents[1] / "scripts" / "migrate_student_chats.py"
    for expected in ("imported", "already_imported"):
        result = subprocess.run(
            [sys.executable, str(script), "--webui-db", str(old), "--lamb-db", db.db_path,
             "--prefix", p, "--source-id", tag, "--apply"],
            capture_output=True, text=True,
        )
        assert result.returncode == 0, (result.stderr, result.stdout)
        assert json.loads(result.stdout)[expected] == 1
    with closing(db.get_connection()) as c:
        [(cid,)] = c.execute(
            f"SELECT conversation_id FROM {p}activity_conversations WHERE activity_user_id=?", (uid,)
        ).fetchall()

    for who, aid in tutors.items():
        url = f"/creator/analytics/assistant/{aid}"
        listing = client.get(f"{url}/chats", headers=headers)
        assert listing.status_code == 200 and [chat["id"] for chat in listing.json()["chats"]] == [cid]
        assert "Confidential Learner" not in listing.text
        for path in (f"chats/{cid}", "analysis-context"):
            answer = client.get(f"{url}/{path}", headers=headers)
            assert answer.status_code == 200
            assert "First answer" in answer.text and "Second answer" in answer.text
            assert "Confidential Learner" not in answer.text
        # The assistant is shared with the teacher. Its owner doesn't teach this class.
        owner_headers = people[who][1]
        listing = client.get(f"{url}/chats", headers=owner_headers)
        assert listing.status_code == 200 and listing.json()["chats"] == []
        assert client.get(f"{url}/chats/{cid}", headers=owner_headers).status_code == 404
        context = client.get(f"{url}/analysis-context", headers=owner_headers)
        assert context.status_code == 200 and "First answer" not in context.text and "Second answer" not in context.text

    # A verified instructor can read both parts, including the other teacher's assistant.
    # Only the activity's own setting can reveal the author's name.
    instructor, instructor_headers = people["owner"]
    with closing(db.get_connection()) as c, c:
        c.execute(f"INSERT INTO {p}activity_instructors VALUES (?,?,?)",
                  (activity["id"], instructor["id"], int(time.time())))
    detail = f"/creator/analytics/assistant/{tutors['colleague']}/chats/{cid}"
    response = client.get(detail, headers=instructor_headers)
    assert response.status_code == 200 and "Confidential Learner" not in response.text
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {p}lti_activities SET identify_chat_originator=1 WHERE id=?", (activity["id"],))
    # Creator keeps its organization-wide anonymization setting even in a named activity.
    assert client.get(detail, headers=instructor_headers).json()["user"]["name"] is None
    named = client.get(f"/creator/analytics/assistant/{tutors['colleague']}/analysis-context", headers=instructor_headers)
    assert named.status_code == 200
    [record] = named.json()["conversations"]
    assert record["chat_id"] == cid and record["originator"] == "Confidential Learner"
    with closing(db.get_connection()) as c, c:
        c.execute(f"DELETE FROM {p}activity_instructors WHERE activity_id=? AND creator_user_id=?",
                  (activity["id"], instructor["id"]))
    assert client.get(detail, headers=instructor_headers).status_code == 403
    own_detail = f"/creator/analytics/assistant/{tutors['owner']}/chats/{cid}"
    assert client.get(own_detail, headers=instructor_headers).status_code == 404


def test_legatus_analysis_follows_the_same_rule(place):
    context = place["client"].get(f"/creator/analytics/assistant/{place['tutor']}/analysis-context", headers=place["people"]["second"][1])
    assert context.status_code == 200
    text = context.text
    assert "A question in the first course" in text and "A question in the second course" not in text


def test_a_colleague_who_never_entered_reads_nothing(place):
    assert listed(place, "colleague")[0] == 403
    assert place["client"].get(f"/creator/analytics/assistant/{place['tutor']}/analysis-context",
                               headers=place["people"]["colleague"][1]).status_code == 403


def test_the_owner_still_reads_every_course_and_its_own_creator_chats(place):
    status, ids = listed(place, "owner")
    assert status == 200 and {place["courses"]["first course"][1], place["courses"]["second course"][1], place["creator_chat"]} <= ids


def test_the_access_lapses_180_days_after_the_last_entry(place):
    db, p = place["db"], place["db"].table_prefix
    activity = place["courses"]["first course"][0]
    second = place["people"]["second"][0]
    stale = int(time.time()) - (teacher_access.READ_DAYS + 1) * 86400
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {p}activity_instructors SET verified_at=? WHERE activity_id=? AND creator_user_id=?",
                  (stale, activity["id"], second["id"]))
    try:
        assert listed(place, "second")[0] == 403
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {p}activity_instructors SET verified_at=? WHERE activity_id=? AND creator_user_id=?",
                      (int(time.time()), activity["id"], second["id"]))
    assert listed(place, "second")[0] == 200


def test_every_chat_activity_lets_its_teachers_read_after_the_upgrade(place):
    """Decision 14: activities created with teacher reading off are covered too."""
    db, p = place["db"], place["db"].table_prefix
    owner = place["people"]["owner"][0]
    closed = LtiActivityManager().configure_activity("closed-" + uuid.uuid4().hex[:6], owner["organization_id"], [place["tutor"]],
                                                     owner["email"], activity_name="Closed", chat_visibility_enabled=False)
    from lamb.migrations import MigrationRunner
    with closing(db.get_connection()) as c, c:
        MigrationRunner(db)._migration_45(c.cursor())
        assert c.execute(f"SELECT chat_visibility_enabled FROM {p}lti_activities WHERE id=?", (closed["id"],)).fetchone()[0] == 1


@pytest.mark.parametrize("who, failure", [("owner", 0), ("second", 0), ("colleague", 0), ("external", 0),
                                         ("owner", 403), ("owner", 500)])
def test_creator_catalogue_keeps_drafts_and_records_one_list_per_session(place, monkeypatch, who, failure):
    from fastapi import HTTPException
    from creator_interface import learning_assistant_proxy as proxy

    db, p = place["db"], place["db"].table_prefix
    if who == "external":
        tag = uuid.uuid4().hex[:8]
        org = db.create_organization(f"elsewhere-{tag}", "Other", config={"features": {}})
        email = f"outsider-{tag}@example.invalid"
        db.create_creator_user(user_email=email, user_name=who, password="a-password-0123456789", organization_id=org)
        person = db.get_creator_user_by_email(email)
        headers = {"Authorization": "Bearer " + lamb_auth.create_token(
            {"sub": str(person["id"]), "email": email, "role": "user"})}
    else:
        person, headers = place["people"][who]
    with closing(db.get_connection()) as conn:
        before = conn.execute(f"SELECT COALESCE(MAX(id),0) FROM {p}call_log").fetchone()[0]
    if failure:
        def unavailable(*, strict):
            assert strict
            if failure == 403:
                raise HTTPException(403, "Denied")
            raise RuntimeError("Private database diagnostic")
        monkeypatch.setattr(proxy.db_manager, "get_list_of_assitants_id_and_name", unavailable)
    response = place["client"].get("/creator/models", headers=headers)
    assert response.status_code == (failure or 200)
    with closing(db.get_connection()) as conn:
        receipts = conn.execute(f"""SELECT l.outcome, l.detail FROM {p}call_log l
                    JOIN {p}access_keys k ON l.key_id=k.id WHERE l.id>? AND l.kind='models'
                    AND k.origin='creator_session' AND k.owner_user_id=?""", (before, person["id"])).fetchall()
    if failure:
        assert receipts == ([("refused", "403")] if failure == 403 else [("failed", "RuntimeError")])
    else:
        models = [m["id"] for m in response.json()["data"]]
        assert (f"lamb_assistant.{place['tutor']}" in models) == (who != "external")
        assert receipts == [("completed", f"{len(models)} listed")]


def test_strict_catalogue_surfaces_storage_failure(place, monkeypatch):
    db = place["db"]
    monkeypatch.setattr(db, "get_connection", lambda: sqlite3.connect(":memory:"))
    with pytest.raises(sqlite3.OperationalError):
        db.get_list_of_assitants_id_and_name(strict=True)
    assert db.get_list_of_assitants_id_and_name() == []
