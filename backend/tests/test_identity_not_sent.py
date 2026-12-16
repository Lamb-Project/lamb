"""No identity goes to the models (access design of 13 December 2026, decision 7).

The debug connector answers with everything it received: the messages and the request body.
A student of an activity that shows names to its teachers, and a teacher calling through a
personal key, ask a question; neither the student's name, username or LMS user id nor the
teacher's address or name may appear in what reached the connector.
"""
import json
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from lamb import access_keys, auth
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant
from lamb.lti_activity_manager import LtiActivityManager
from lamb.modules.chat import student

STUDENT = {"lms": "lms-identity-777", "username": "zelda.uniquename", "display": "Zelda Uniquename"}


@pytest.fixture(scope="module")
def place():
    import main
    db = LambDatabaseManager()
    tag = uuid.uuid4().hex[:8]
    org = db.create_organization(f"identity-{tag}", "Identity", config={"features": {"api_access": True}})
    email = f"professor.unusual-{tag}@example.invalid"
    db.create_creator_user(user_email=email, user_name="Professor Unusualname", password="a-password-0123456789",
                           organization_id=org)
    teacher = db.get_creator_user_by_email(email)
    aid = db.add_assistant(Assistant(
        name=f"Echo {tag}", organization_id=org, owner=email,
        api_callback=json.dumps({"prompt_processor": "simple_augment", "rag_processor": "no_rag", "connector": "bypass",
                                 "llm": "debug-bypass"}),
        description="", system_prompt="Teach.", prompt_template="{user_input}", pre_retrieval_endpoint="",
        post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=0, RAG_collections=""))
    db.publish_assistant(aid, f"Echo {tag}", email, f"g-{aid}", "Echo", f"identity-{tag}")
    activity = LtiActivityManager().configure_activity(f"identity-{tag}", org, [aid], email, activity_name="Identity",
                                                       chat_visibility_enabled=True)
    with student.database() as (c, p):
        c.execute(f"UPDATE {p}lti_activities SET identify_chat_originator=1 WHERE id=?", (activity["id"],))
    return {"db": db, "aid": aid, "activity": activity, "teacher": teacher, "email": email,
            "client": TestClient(main.app, raise_server_exceptions=False)}


def test_a_students_turn_carries_no_identity_even_where_teachers_see_names(place):
    uid = student.enrollment(place["activity"], STUDENT["lms"], STUDENT["username"], STUDENT["display"], False)
    with student.database() as (c, p):
        c.execute(f"UPDATE {p}lti_activity_users SET consent_given_at=? WHERE id=?", (int(time.time()), uid))
    place["client"].cookies.set(student.COOKIE, auth.create_token({
        "scope": "activity_chat", "type": "native_student_chat", "activity": place["activity"]["id"],
        "participant": uid, "lms_instance": ""}))
    api = f"/lamb/v1/modules/chat/student/{place['activity']['id']}"
    page = {"x-lamb-chat": "1"}
    chat = place["client"].post(f"{api}/chats", headers=page, json={"assistant_id": place["aid"]}).json()["id"]
    turn = place["client"].post(f"{api}/chats/{chat}/turn", headers=page, json={
        "content": "What is photosynthesis?", "revision": 0, "request_id": str(uuid.uuid4())})
    assert turn.status_code == 200 and '"done":true' in turn.text, turn.text
    received = place["client"].get(f"{api}/chats/{chat}").json()["messages"][-1]["content"]
    assert "What is photosynthesis?" in received and "Teach." in received        # the echo is what the model got
    for trace in (*STUDENT.values(), "zelda", "Uniquename"):
        assert trace.lower() not in received.lower(), trace


def test_a_call_with_a_teachers_key_carries_no_identity(place):
    _, secret = access_keys.issue(place["db"], origin="teacher", organization_id=place["teacher"]["organization_id"],
                                  owner_user_id=place["teacher"]["id"], assistant_ids=[place["aid"]], label="echo")
    answer = place["client"].post("/v1/chat/completions", headers={"Authorization": f"Bearer {secret}"}, json={
        "model": f"lamb_assistant.{place['aid']}", "stream": False,
        "messages": [{"role": "user", "content": "What is respiration?"}]})
    assert answer.status_code == 200, answer.text
    received = answer.json()["choices"][0]["message"]["content"]
    assert "What is respiration?" in received
    for trace in (place["email"], "Professor", "Unusualname", "professor.unusual", secret):
        assert trace.lower() not in received.lower(), trace
