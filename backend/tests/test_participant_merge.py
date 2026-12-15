"""Doubled participant lines become one at the upgrade (access design of 13 December 2026, decision 17).

A release with Open WebUI named a participant after the username; a change of the activity's
privacy setting in the LMS gave one person two lines. Juanan's acceptance test: after the
upgrade the person finds both histories.
"""
import json
import sqlite3
import uuid
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from lamb import access_keys, auth, conversations, participants
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant
from lamb.lti_activity_manager import LtiActivityManager
from lamb.modules.chat import student


@pytest.fixture(scope="module")
def place():
    import config
    import main
    db = LambDatabaseManager()
    owner = db.get_creator_user_by_email(config.LAMB_ADMIN_EMAIL)
    tutor = db.add_assistant(Assistant(
        name="Merge tutor " + uuid.uuid4().hex[:6], organization_id=owner["organization_id"], owner=owner["email"],
        api_callback=json.dumps({"prompt_processor": "simple_augment", "rag_processor": "no_rag",
                                 "connector": "bypass", "llm": "simple-bypass"}),
        description="", system_prompt="Teach.", prompt_template="{user_input}", pre_retrieval_endpoint="",
        post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=0, RAG_collections=""))
    activity = LtiActivityManager().configure_activity("merge-" + uuid.uuid4().hex[:8], owner["organization_id"], [tutor],
                                                       owner["email"], activity_name="Merge")
    return {"db": db, "activity": activity, "tutor": tutor,
            "client": TestClient(main.app, raise_server_exceptions=False, follow_redirects=False)}


def line(place, email, name, subject, last_access, consent=None, owi=None):
    db, p = place["db"], place["db"].table_prefix
    uid = db.create_lti_activity_user(place["activity"]["id"], email, user_name=name, user_display_name=name,
                                      lms_user_id=subject, owi_user_id=owi or "owi-" + uuid.uuid4().hex)
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {p}lti_activity_users SET last_access_at=?, consent_given_at=?, access_count=2 WHERE id=?",
                  (last_access, consent, uid))
    return uid


def conversation(place, uid, title):
    db, p = place["db"], place["db"].table_prefix
    key = access_keys.for_activity(db, place["activity"]["id"])
    with closing(db.get_connection()) as c, c:
        cid = conversations.new(c, p, key, place["tutor"])
        c.execute(f"INSERT INTO {p}activity_conversations VALUES (?,?,?,0,1)", (cid, uid, title))
    return cid


def merge(place):
    db = place["db"]
    with closing(db.get_connection()) as c, c:
        return participants.merge_doubles(c.cursor(), db.table_prefix)


def rows(place, subject):
    db, p = place["db"], place["db"].table_prefix
    with closing(db.get_connection()) as c:
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute(f"SELECT * FROM {p}lti_activity_users WHERE activity_id=? AND lms_user_id=?",
                                           (place["activity"]["id"], subject))]


def test_both_histories_belong_to_one_participant_after_the_upgrade(place):
    by_id = line(place, "lms-9001_link@lamb-lti.local", "lms-9001", "lms-9001", last_access=100, consent=50, owi="owi-by-id")
    by_name = line(place, "marta.vila_link@lamb-lti.local", "marta.vila", "lms-9001", last_access=200)
    first = conversation(place, by_id, "Before the privacy change")
    second = conversation(place, by_name, "After the privacy change")
    lone = line(place, "solo_link@lamb-lti.local", "solo.one", "lms-9002", last_access=10)
    assert merge(place) == 1
    left = rows(place, "lms-9001")
    assert [r["id"] for r in left] == [by_name]
    assert left[0]["user_name"] == "marta.vila" and left[0]["consent_given_at"] == 50 and left[0]["access_count"] == 4
    assert [r["id"] for r in rows(place, "lms-9002")] == [lone]
    db, p = place["db"], place["db"].table_prefix
    with closing(db.get_connection()) as c:
        assert participants.participant_for_alias(c.cursor(), p, "owi-by-id") == by_name
    # The person enters the activity once more and finds both conversations.
    uid = student.enrollment(place["activity"], "lms-9001", "marta.vila", "Marta Vila", False)
    assert uid == by_name
    token = auth.create_token({"scope": "activity_chat", "type": "native_student_chat",
                               "activity": place["activity"]["id"], "participant": uid, "lms_instance": ""})
    place["client"].cookies.set(student.COOKIE, token)
    listed = place["client"].get(f"/lamb/v1/modules/chat/student/{place['activity']['id']}/history").json()["chats"]
    assert {c["id"] for c in listed} >= {first, second}
    assert merge(place) == 0          # a second run changes nothing


def test_different_people_are_never_merged(place):
    a = line(place, "ana_link@lamb-lti.local", "ana.r", "lms-9100", last_access=1)
    b = line(place, "anna_link@lamb-lti.local", "ana.r", "lms-9101", last_access=2)
    merge(place)
    assert [r["id"] for r in rows(place, "lms-9100")] == [a] and [r["id"] for r in rows(place, "lms-9101")] == [b]
