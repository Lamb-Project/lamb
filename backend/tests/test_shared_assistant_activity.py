"""A grant carries the assistant's read access independently of a course role."""
import time
from contextlib import closing
from uuid import uuid4

import pytest

from lamb import access_keys, conversations
from lamb.lti_activity_manager import LtiActivityManager
from lamb.auth_context import AuthContext
from tests.test_access_keys import BYPASS, sql
from tests.test_scenario_completion_pipeline import MESSAGES, calls, case, runner
from tests.test_teacher_access import place as school


@pytest.fixture
def place(school):
    # Reuse the scenario fixture with an owner and two ordinary colleagues.
    return dict(school, people=dict(school["people"], member=school["people"]["owner"]))


@pytest.fixture
def pair(place, case):
    colleague, headers = place["people"]["second"]
    assert case.db.share_assistant(case.aid, colleague["id"], case.teacher["id"])
    return case, colleague, headers


def test_colleague_can_read_the_template_but_cannot_change_or_delete_the_tutor(pair, place):
    c, colleague, headers = pair
    response = c.client.get(f"/creator/assistant/get_assistant/{c.aid}", headers=headers)
    assert response.status_code == 200
    view = response.json()
    assert view["system_prompt"] == "Grade a program."
    assert view["prompt_template"] == "Submission {user_input}"
    assert view["explicitly_shared"] and not view["is_owner"]
    auth = AuthContext(user=colleague, organization={"id": c.teacher["organization_id"]}, token_payload={})
    assert not auth.can_modify_assistant(c.aid)
    assert not auth.can_delete_assistant(c.aid)
    assert c.db.is_assistant_shared_with_user(c.aid, colleague["id"])
    other = place["people"]["colleague"][0]
    assert not c.db.is_assistant_shared_with_user(c.aid, other["id"])


def test_shared_teacher_can_inspect_one_question_and_the_owners_saved_result(pair, monkeypatch):
    c, _, headers = pair
    assistant = c.db.get_assistant_by_id(c.aid)
    assistant.prompt_template = "Submission {user_input} Reference {context}"
    assert c.db.update_assistant(c.aid, assistant)
    passage = "A loop repeats a set of instructions."

    async def course_material(*args, **kwargs):
        return {"context": passage, "sources": []}

    monkeypatch.setattr(runner, "get_rag_context", course_material)
    request = dict(messages=MESSAGES, stream=False, persist_chat=False, debug_bypass=True)
    view = c.client.post(f"/creator/assistant/{c.aid}/chat/completions", headers=headers, json=request)
    assert view.is_success
    assert view.json()["model"] == "debug-bypass"
    prepared = view.json()["prepared_messages"]
    assert all(text in str(prepared) for text in ("Grade a program.", MESSAGES[0]["content"], passage))
    assert c.client.get(c.path + "/runs", headers=headers).json() == []
    assert c.client.get(f"/creator/analytics/assistant/{c.aid}/chats", headers=headers).json()["total"] == 0
    assert c.client.post(c.path + "/run", headers=headers, json=c.body).status_code == 403
    saved = c.client.post(c.path + "/run", headers=c.headers, json=dict(c.body, debug_bypass=True))
    assert saved.is_success
    result = c.client.get(c.path + "/runs/" + saved.json()["id"], headers=headers)
    assert result.is_success
    for data in (view.json(), result.json()["output"]):
        rendered = data["choices"][0]["message"]["content"]
        assert all(text in rendered for text in ("Grade a program.", MESSAGES[0]["content"], passage))
    assert not c.sent


def test_owners_creator_list_contains_the_shared_teachers_chat(pair):
    c, colleague, headers = pair
    response = c.client.post(f"/creator/assistant/{c.aid}/chat/completions", headers=headers,
                             json=dict(messages=MESSAGES, stream=False))
    assert response.is_success
    [record] = calls(c)
    assert record[:3] == ("creator_session", colleague["id"], "completed")
    chat_id = record[-1]
    assert chat_id
    url = f"/creator/analytics/assistant/{c.aid}/chats"
    listing = c.client.get(url, headers=c.headers)
    assert listing.is_success
    [row] = listing.json()["chats"]
    assert row["id"] == chat_id and row["source"] == "lamb_internal"
    detail = c.client.get(f"{url}/{chat_id}", headers=c.headers)
    assert detail.is_success and MESSAGES[0]["content"] in detail.text and "Grade 8" in detail.text


def test_saved_app_chat_is_visible_in_the_correct_assistants_activity(pair):
    c, teacher, _ = pair
    db, tag = c.db, uuid4().hex[:8]
    org = teacher["organization_id"]
    # Stored app turns use the streaming path. Reuse the local echo assistant
    # from test_access_keys, since the scenario fixture stubs a single response.
    tutor = db.get_assistant_by_id(c.aid)
    tutor.api_callback = BYPASS
    assert db.update_assistant(c.aid, tutor)
    settings = db.get_organization_by_id(org)["config"]
    assert db.update_organization_config(org, {**settings, "features": {"api_access": True}})
    assert db.publish_assistant(c.aid, "Tutor", c.teacher["email"], f"group-{tag}", "Tutor", f"pub-{tag}")
    row, secret = access_keys.issue(db, origin="teacher", organization_id=org,
                                    owner_user_id=teacher["id"], assistant_ids=[c.aid])
    headers = {"Authorization": f"Bearer {secret}"}
    model = f"lamb_assistant.{c.aid}"
    record = c.client.post("/v1/conversations", headers=headers, json={"model": model})
    assert record.is_success
    cid = record.json()["id"]
    turn = c.client.post("/v1/chat/completions", headers=headers,
                         json=dict(model=model, messages=MESSAGES, conversation_id=cid))
    assert turn.is_success
    stored = c.client.get(f"/v1/conversations/{cid}", headers=headers)
    assert stored.is_success and MESSAGES[0]["content"] in stored.text
    events = sql(db, f"SELECT assistant_id, conversation_id FROM {db.table_prefix}call_log WHERE key_id=?", row["id"])
    assert [tuple(event) for event in events] == [(c.aid, cid)]
    source = f"/creator/analytics/assistant/{c.aid}/chats"
    listing = c.client.get(source, headers=c.headers)
    assert listing.is_success
    [entry] = listing.json()["chats"]
    assert entry["id"] == cid and entry["source"] == "api"
    assert secret not in listing.text
    # A stateless call and a conversation created with no turns never add
    # transcript rows. They must not be confused with the stored dialogue.
    unsaved = c.client.post("/v1/chat/completions", headers=headers, json=dict(model=model, messages=MESSAGES))
    assert unsaved.is_success
    assert c.client.post("/v1/conversations", headers=headers, json={"model": model}).is_success
    base = f"/creator/analytics/assistant/{c.aid}"
    for who in (c.headers, pair[2]):
        def read(route):
            response = c.client.get(base + route, headers=who)
            assert response.is_success, route
            assert secret not in response.text and teacher["email"] not in response.text
            return response.json()

        assert read("/chats?source=api")["total"] == 1
        assert read("/chats?source=activity")["total"] == 0
        assert read("/chats?source=lamb_internal")["total"] == 0
        assert read("/chats?source=api&search_content=print")["total"] == 1
        assert read(f"/chats/{cid}?source=api")["user"] == dict(id=None, name=None, email=None)
        stats = read("/stats?source=api")["stats"]
        assert stats["api_calls"] == 2 and stats["api_calls_without_history"] == 1
        assert stats["api_chats"] == stats["total_chats"] == 1
        assert stats["total_messages"] == 2 and stats["unique_users"] == 0
        assert read("/stats?source=activity")["stats"]["api_calls"] == 0
        assert sum(d["chat_count"] for d in read("/timeline?source=api")["data"]) == 1
        [context] = read("/analysis-context")["conversations"]
        assert context["source"] == "api" and context["chat_id"] == cid
        assert MESSAGES[0]["content"] in str(context)
        csv = c.client.get(base + "/chats/export?source=api", headers=who)
        assert csv.is_success and MESSAGES[0]["content"] in csv.text
        assert "Anonymous" in csv.text and secret not in csv.text and teacher["email"] not in csv.text
        assert cid not in c.client.get(base + "/chats/export?source=activity", headers=who).text

    assert c.db.unshare_assistant(c.aid, teacher["id"])
    assert c.client.get(base + "/chats", headers=pair[2]).status_code == 403
    assert c.client.get(base + "/chats", headers=c.headers).json()["total"] == 1


def test_same_organization_and_chat_access_do_not_include_inspection(pair):
    c, teacher, headers = pair
    assert c.db.unshare_assistant(c.aid, teacher["id"])
    data = c.client.get(f"/creator/assistant/get_assistant/{c.aid}", headers=headers)
    assert data.is_success and not data.json()["explicitly_shared"]
    for route in ("scenarios", "runs", "evaluations"):
        assert c.client.get(c.path + "/" + route, headers=headers).status_code == 403
    request = dict(messages=MESSAGES, stream=False, persist_chat=False, debug_bypass=True)
    view = c.client.post(f"/creator/assistant/{c.aid}/chat/completions", headers=headers, json=request)
    assert view.status_code == 403 and not c.sent


def test_detail_identifies_a_chat_by_source_and_id(pair):
    c, teacher, headers = pair
    cid = str(uuid4())
    db, p = c.db, c.db.table_prefix
    activity = LtiActivityManager().configure_activity(
        "discussion-" + cid, teacher["organization_id"], [c.aid], teacher["email"],
        activity_name="A class", chat_visibility_enabled=True)
    uid = db.create_lti_activity_user(activity["id"], "student-" + cid + "@example.invalid",
                                     user_display_name="A Student", user_name="learner", lms_user_id=cid)
    with closing(db.get_connection()) as conn, conn:
        key = access_keys.for_activity(db, activity["id"])
        cid = conversations.new(conn, p, key, c.aid)
        conn.execute(f"INSERT INTO {p}activity_conversations VALUES (?,?,?,0,?)",
                     (cid, uid, "Student question", int(time.time())))
    assert db.create_lamb_chat(cid, teacher["id"], c.aid, title="Teacher question")
    base = f"/creator/analytics/assistant/{c.aid}/chats"
    assert c.client.get(base + "/" + cid, headers=headers).status_code == 404
    for name, title in (("lamb_internal", "Teacher question"), ("activity", "Student question")):
        result = c.client.get(f"{base}/{cid}?source={name}", headers=headers)
        assert result.is_success and result.json()["title"] == title and result.json()["source"] == name
    assert c.client.get(f"{base}/{cid}?source=api", headers=headers).status_code == 404
    assert c.client.get(base + "?source=unknown", headers=headers).status_code == 422
