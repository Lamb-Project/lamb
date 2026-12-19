"""One store for what was said (access design of 13 December 2026, decisions 15 and 16).

The core keeps the messages under the key a conversation belongs to and holds no person; the
student chat keeps its index of whose conversation is whose. A question is on record when it
arrives; an answer that is stopped is kept as far as it came, marked interrupted.
"""
import asyncio
import json
import sqlite3
import time
import uuid
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from lamb import access_keys, auth, conversations, native_chat
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant
from lamb.lti_activity_manager import LtiActivityManager
from lamb.modules.chat import student

API = "/lamb/v1/modules/chat/student"


@pytest.fixture(scope="module")
def place():
    import config
    import main
    db = LambDatabaseManager()
    owner = db.get_creator_user_by_email(config.LAMB_ADMIN_EMAIL)

    def assistant(llm):
        return db.add_assistant(Assistant(
            name="Store tutor " + uuid.uuid4().hex[:6], organization_id=owner["organization_id"], owner=owner["email"],
            api_callback=json.dumps({"prompt_processor": "simple_augment", "rag_processor": "no_rag",
                                     "connector": "bypass", "llm": llm}),
            description="", system_prompt="Teach.", prompt_template="{user_input}", pre_retrieval_endpoint="",
            post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=0, RAG_collections=""))
    echo = assistant("simple-bypass")
    activity = LtiActivityManager().configure_activity(
        "store-" + uuid.uuid4().hex[:8], owner["organization_id"], [echo], owner["email"], activity_name="Store")
    return {"db": db, "activity": activity, "echo": echo,
            "client": TestClient(main.app, raise_server_exceptions=False, follow_redirects=False)}


def enter(place, subject):
    uid = student.enrollment(place["activity"], subject, subject, subject.title(), False)
    token = auth.create_token({"scope": "activity_chat", "type": "native_student_chat",
                               "activity": place["activity"]["id"], "participant": uid, "lms_instance": ""})
    place["client"].cookies.set(student.COOKIE, token)
    return uid, f"{API}/{place['activity']['id']}"


def new_chat(place, api):
    return place["client"].post(f"{api}/chats", headers={"x-lamb-chat": "1"}, json={"assistant_id": place["echo"]}).json()["id"]


def stored(place, cid):
    p = place["db"].table_prefix
    with closing(place["db"].get_connection()) as c:
        row = c.execute(f"SELECT chat, revision, pending_key, key_id FROM {p}conversations WHERE id=?", (cid,)).fetchone()
    return json.loads(row[0]), row[1], row[2], row[3]


def test_a_complete_turn_keeps_question_and_answer_under_the_activitys_key(place):
    uid, api = enter(place, "store-one")
    cid = new_chat(place, api)
    answered = place["client"].post(f"{api}/chats/{cid}/turn", headers={"x-lamb-chat": "1"},
                                    json={"content": "What is a root?", "revision": 0, "request_id": str(uuid.uuid4())})
    assert answered.status_code == 200 and '"done":true' in answered.text
    chat, revision, pending, key_id = stored(place, cid)
    line = native_chat.selected_messages(chat)
    # The test connector echoes the question, with the blank lines it streams around it.
    assert [(m["role"], m["content"].strip()) for m in line] == [("user", "What is a root?"), ("assistant", "What is a root?")]
    assert revision == 2 and pending is None
    assert key_id == access_keys.for_activity(place["db"], place["activity"]["id"]).id


def test_the_core_holds_no_person(place):
    p = place["db"].table_prefix
    with closing(place["db"].get_connection()) as c:
        columns = {r[1] for r in c.execute(f"PRAGMA table_info({p}conversations)")}
    assert columns == {"id", "key_id", "assistant_id", "chat", "created_at", "updated_at", "revision", "pending_key", "pending_since"}


def test_a_conversation_answers_only_to_its_own_key(place):
    uid, api = enter(place, "store-two")
    cid = new_chat(place, api)
    db, p = place["db"], place["db"].table_prefix
    own = access_keys.for_activity(db, place["activity"]["id"])
    other = LtiActivityManager().configure_activity("store-other-" + uuid.uuid4().hex[:6], place["activity"]["organization_id"],
                                                    [place["echo"]], place["activity"]["owner_email"], activity_name="Other")
    foreign = access_keys.for_activity(db, other["id"])
    with closing(db.get_connection()) as c:
        c.row_factory = sqlite3.Row
        assert conversations.read(c, p, own, cid)["id"] == cid
        assert conversations.read(c, p, foreign, cid) is None


def run(coro):
    return asyncio.run(coro)


def test_a_stopped_answer_keeps_the_question_and_what_came_marked_interrupted(place):
    uid, api = enter(place, "store-three")
    cid = new_chat(place, api)
    key = access_keys.for_activity(place["db"], place["activity"]["id"])
    question = " ".join(f"word{i}" for i in range(60))

    async def stop_early():
        events = await conversations.turn(place["db"], key, cid, question, 0, uuid.uuid4())
        first = await events.__anext__()
        await events.aclose()
        return first
    kind, _ = run(stop_early())
    assert kind == "delta"
    chat, revision, pending, _ = stored(place, cid)
    line = native_chat.selected_messages(chat)
    assert [m["role"] for m in line] == ["user", "assistant"] and line[0]["content"] == question
    assert line[1].get("interrupted") is True and 0 < len(line[1]["content"]) < len(question)
    assert pending is None
    shown = place["client"].get(f"{api}/chats/{cid}").json()["messages"]
    assert shown[1]["interrupted"] is True
    p = place["db"].table_prefix
    with closing(place["db"].get_connection()) as c:
        outcome = c.execute(f"SELECT outcome FROM {p}call_log WHERE conversation_id=? ORDER BY id DESC", (cid,)).fetchone()[0]
    assert outcome == "interrupted"


def test_a_failed_answer_keeps_the_question(place, monkeypatch):
    uid, api = enter(place, "store-four")
    cid = new_chat(place, api)
    key = access_keys.for_activity(place["db"], place["activity"]["id"])
    from lamb.completions import main as runner

    async def failing(*args, **kwargs):
        raise RuntimeError("provider down")
    monkeypatch.setattr(runner, "run_lamb_assistant", failing)
    with pytest.raises(RuntimeError):
        run(conversations.turn(place["db"], key, cid, "Still on record?", 0, uuid.uuid4()))
    chat, revision, pending, _ = stored(place, cid)
    assert [(m["role"], m["content"]) for m in native_chat.selected_messages(chat)] == [("user", "Still on record?")]
    assert pending is None and revision == 1


def test_a_turn_while_another_is_answering_is_refused(place):
    uid, api = enter(place, "store-five")
    cid = new_chat(place, api)
    p = place["db"].table_prefix
    with closing(place["db"].get_connection()) as c, c:
        c.execute(f"UPDATE {p}conversations SET pending_key='other', pending_since=? WHERE id=?", (int(time.time()), cid))
    busy = place["client"].post(f"{api}/chats/{cid}/turn", headers={"x-lamb-chat": "1"},
                                json={"content": "Me too", "revision": 0, "request_id": str(uuid.uuid4())})
    assert busy.status_code == 409


# ------------------------------------------------------------- moving 0.9's first form

def test_the_first_form_moves_into_the_one_store(tmp_path):
    from lamb import access_keys as keys
    c = sqlite3.connect(tmp_path / "first-form.db")
    p = "T_"
    c.executescript(f"""
        CREATE TABLE {p}assistants (id INTEGER PRIMARY KEY, organization_id INTEGER, owner TEXT, name TEXT);
        CREATE TABLE {p}lti_activities (id INTEGER PRIMARY KEY, organization_id INTEGER, activity_name TEXT,
            status TEXT DEFAULT 'active', identify_chat_originator INTEGER NOT NULL DEFAULT 0, activity_type TEXT, setup_config TEXT);
        CREATE TABLE {p}lti_activity_users (id INTEGER PRIMARY KEY, activity_id INTEGER, user_display_name TEXT);
        CREATE TABLE {p}Creator_users (id INTEGER PRIMARY KEY, user_email TEXT);
        INSERT INTO {p}assistants VALUES (5, 1, 'teacher@example.invalid', 'Tutor');
        INSERT INTO {p}lti_activities (id, organization_id, activity_name, identify_chat_originator) VALUES (3, 1, 'Seminar', 1);
        INSERT INTO {p}lti_activity_users VALUES (8, 3, 'Ana Pons');
    """)
    cursor = c.cursor()
    keys.migrate(cursor, p)
    native_chat.migrate(cursor, p)
    graph = json.dumps({"history": {"currentId": "a", "messages": {
        "q": {"id": "q", "role": "user", "content": "Hi", "parentId": None, "childrenIds": ["a", "b"]},
        "b": {"id": "b", "role": "assistant", "content": "Also", "parentId": "q", "childrenIds": []},
        "a": {"id": "a", "role": "assistant", "content": "Hello", "parentId": "q", "childrenIds": []}}}})
    c.execute(f"INSERT INTO {p}student_chats (id, activity_user_id, assistant_id, title, chat, archived, created_at, updated_at, revision) "
              "VALUES ('chat-1', 8, 5, 'Hi', ?, 1, 10, 20, 3)", (graph,))
    c.execute(f"INSERT INTO {p}student_chat_assistants VALUES ('chat-1', 5)")
    c.execute(f"INSERT INTO {p}student_prompt_filter_states VALUES ('chat-1', 5, '8', 1, 'Teach.', 'null')")
    c.execute(f"INSERT INTO {p}student_attachment_blobs VALUES ('d1', x'00')")
    c.execute(f"INSERT INTO {p}student_chat_attachments VALUES ('f1', 'chat-1', 'q', 'notes.txt', 'text/plain', 'd1')")
    c.execute(f"INSERT INTO {p}chat_imports VALUES ('campus', 'old-1', 'digest', 'chat-1')")
    c.execute(f"INSERT INTO {p}student_chat_attachments VALUES ('f2', 'chat-1', 'b', 'copy.txt', 'text/plain', 'd1')")
    totals = conversations.migrate(cursor, p)
    assert totals == dict(conversations=1, omitted_messages=1, omitted_files=1, duplicate_files=0,
                          files_kept_with_chat=0, blobs_released=0)
    key = c.execute(f"SELECT id FROM {p}access_keys WHERE activity_id=3 AND origin='activity'").fetchone()[0]
    assert c.execute(f"SELECT id, key_id, assistant_id, revision FROM {p}conversations").fetchall() == [("chat-1", key, 5, 3)]
    assert c.execute(f"SELECT * FROM {p}activity_conversations").fetchall() == [("chat-1", 8, "Hi", 1, 10)]
    assert c.execute(f"SELECT owner FROM {p}conversation_prompts").fetchall() == [(str(key),)]
    assert c.execute(f"SELECT conversation_id, filename FROM {p}conversation_attachments").fetchall() == [("chat-1", "notes.txt")]
    assert c.execute(f"SELECT native_id FROM {p}chat_imports").fetchall() == [("chat-1",)]
    assert c.execute(f"SELECT id, title, display_name FROM {p}activity_chat_reports").fetchall() == [("chat-1", "Hi", "Ana Pons")]
    left = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not {f"{p}student_chats", f"{p}student_chat_assistants", f"{p}student_prompt_filter_states",
                f"{p}student_chat_attachments", f"{p}student_attachment_blobs"} & left
    conversations.migrate(cursor, p)          # again: nothing more happens
    assert c.execute(f"SELECT COUNT(*) FROM {p}conversations").fetchone()[0] == 1
