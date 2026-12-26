"""Keys that name the assistants they open, and one record per call.

Decisions under test: every call to the model list and to chat carries a key; a key names
its assistants; no key opens everything and the system token opens nothing (31); a key issued
before keeps working and names what its owner could open that day (30); every call leaves one
line with its key and its outcome, an interrupted call included, and no text.
"""
import asyncio
import hashlib
import json
import time
import uuid
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

import config
from lamb import access_keys
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant
from lamb.lti_activity_manager import LtiActivityManager

BYPASS = json.dumps({"prompt_processor": "simple_augment", "rag_processor": "no_rag",
                     "connector": "bypass", "llm": "simple-bypass"})


def sql(db, query, *params):
    with closing(db.get_connection()) as c, c:
        return c.execute(query, params).fetchall()


@pytest.fixture(scope="module")
def world():
    db = LambDatabaseManager()
    tag = uuid.uuid4().hex[:8]
    org_a = db.create_organization(f"keys-a-{tag}", "Keys A", config={"features": {"api_access": True}})
    org_b = db.create_organization(f"keys-b-{tag}", "Keys B", config={"features": {"api_access": True}})
    people = {}
    for name, org in (("teacher", org_a), ("colleague", org_a), ("outsider", org_b)):
        email = f"{name}-{tag}@example.invalid"
        db.create_creator_user(user_email=email, user_name=name, password="a-password-0123456789", organization_id=org)
        people[name] = db.get_creator_user_by_email(email)

    def assistant(name, owner, org, published=True):
        aid = db.add_assistant(Assistant(name=f"{name}-{tag}", organization_id=org, owner=owner["email"], api_callback=BYPASS,
                                         description="", system_prompt="Teach.", prompt_template="{user_input}",
                                         pre_retrieval_endpoint="", post_retrieval_endpoint="", RAG_endpoint="",
                                         RAG_Top_k=0, RAG_collections=""))
        if published:
            assert db.publish_assistant(aid, name, owner["email"], f"g-{aid}", name, f"pub-{tag}-{aid}")
        return aid

    a = {"own": assistant("own", people["teacher"], org_a),
         "draft": assistant("draft", people["teacher"], org_a, published=False),
         "shared": assistant("shared", people["colleague"], org_a),
         "unshared": assistant("unshared", people["colleague"], org_a),
         "elsewhere": assistant("elsewhere", people["outsider"], org_b)}
    assert db.share_assistant(a["shared"], people["teacher"]["id"], people["colleague"]["id"])
    return {"db": db, "tag": tag, "org_a": org_a, "org_b": org_b, "people": people, "a": a}


def issue(world, *named, **extra):
    t = world["people"]["teacher"]
    row, secret = access_keys.issue(world["db"], origin="teacher", organization_id=world["org_a"],
                                    owner_user_id=t["id"], assistant_ids=named, **extra)
    return row, secret


# ------------------------------------------------------------------------------ the keys

def test_a_key_issued_before_keeps_working_and_names_what_its_owner_could_open(world):
    db, t, a = world["db"], world["people"]["teacher"], world["a"]
    secret = "lamb_ak_issued-before-" + world["tag"]
    p = db.table_prefix
    sql(db, f"""INSERT INTO {p}api_keys (key_hash, key_prefix, creator_user_id, organization_id, label, status, created_at)
        VALUES (?,?,?,?,?,'active',?)""", hashlib.sha256(secret.encode()).hexdigest(), secret[:12], t["id"],
        world["org_a"], "from 0.8", int(time.time()))
    with closing(db.get_connection()) as c, c:
        access_keys.migrate(c.cursor(), p)          # what the upgrade runs; again, it adds nothing twice
        access_keys.migrate(c.cursor(), p)
    key = access_keys.from_bearer(db, secret)
    assert key is not None and key.origin == "teacher" and key.owner_user_id == t["id"]
    assert access_keys.assistant_ids(db, key) == {a["own"], a["shared"]}
    assert len(sql(db, f"SELECT 1 FROM {p}access_keys WHERE key_hash=?", hashlib.sha256(secret.encode()).hexdigest())) == 1


@pytest.mark.parametrize("token", [None, "", "wrong", "lamb_ak_unknown", "Bearer lamb_ak_x"])
def test_what_is_not_a_live_key_opens_nothing(world, token):
    assert access_keys.from_bearer(world["db"], token) is None


def test_the_system_token_is_not_a_key(world):
    assert access_keys.from_bearer(world["db"], config.LAMB_BEARER_TOKEN) is None


def test_a_key_names_its_assistants_and_opens_only_those(world):
    row, secret = issue(world, world["a"]["own"])
    key = access_keys.from_bearer(world["db"], secret)
    assert access_keys.assistant_ids(world["db"], key) == {world["a"]["own"]}
    assert not access_keys.opens(world["db"], key, world["a"]["shared"])
    assert not access_keys.opens(world["db"], key, world["a"]["elsewhere"])
    assert sql(world["db"], f"SELECT last_used_at FROM {world['db'].table_prefix}access_keys WHERE id=?", row["id"])[0][0]


def test_a_teachers_key_follows_what_the_teacher_may_still_use(world):
    db, a, t = world["db"], world["a"], world["people"]["teacher"]
    row, secret = issue(world, a["shared"])
    key = access_keys.from_bearer(db, secret)
    assert access_keys.opens(db, key, a["shared"])
    sql(db, f"DELETE FROM {db.table_prefix}assistant_shares WHERE assistant_id=? AND shared_with_user_id=?", a["shared"], t["id"])
    try:
        assert not access_keys.opens(db, key, a["shared"])
    finally:
        assert db.share_assistant(a["shared"], t["id"], world["people"]["colleague"]["id"])


@pytest.mark.parametrize("change", ["revoked", "expired", "owner disabled", "owner retired", "no API access"])
def test_a_key_stops(world, change):
    db, t = world["db"], world["people"]["teacher"]
    row, secret = issue(world, world["a"]["own"], expires_at=int(time.time()) - 1 if change == "expired" else None)
    if change != "expired":
        assert access_keys.from_bearer(db, secret) is not None
    org = db.get_organization_by_id(world["org_a"])
    try:
        if change == "revoked":
            assert access_keys.revoke(db, row["id"], owner_user_id=world["people"]["colleague"]["id"]) is False
            assert access_keys.revoke(db, row["id"], owner_user_id=t["id"], by=t["id"])
        elif change == "owner disabled":
            db.disable_user(t["id"])
        elif change == "owner retired":
            sql(db, f"UPDATE {db.table_prefix}Creator_users SET user_type='end_user' WHERE id=?", t["id"])
        elif change == "no API access":
            db.update_organization_config(world["org_a"], {**org["config"], "features": {"api_access": False}})
        assert access_keys.from_bearer(db, secret) is None
    finally:
        db.enable_user(t["id"])
        sql(db, f"UPDATE {db.table_prefix}Creator_users SET user_type='creator' WHERE id=?", t["id"])
        db.update_organization_config(world["org_a"], {**org["config"], "features": {"api_access": True}})


def test_what_cannot_be_issued(world):
    db, t, a = world["db"], world["people"]["teacher"], world["a"]
    with pytest.raises(ValueError):
        access_keys.issue(db, origin="teacher", organization_id=world["org_a"], owner_user_id=t["id"], assistant_ids=[])
    with pytest.raises(ValueError):
        access_keys.issue(db, origin="org_admin", organization_id=world["org_a"], owner_user_id=t["id"], assistant_ids=[a["own"]])
    with pytest.raises(ValueError):
        access_keys.issue(db, origin="activity", organization_id=world["org_a"], owner_user_id=t["id"], assistant_ids=[a["own"]])


def test_the_activity_key_opens_what_the_activity_binds(world):
    db, a, t = world["db"], world["a"], world["people"]["teacher"]
    activity = LtiActivityManager().configure_activity(f"keys-{world['tag']}", world["org_a"], [a["own"]], t["email"],
                                                       activity_name="Keys seminar")
    key = access_keys.for_activity(db, activity["id"])
    assert key == access_keys.for_activity(db, activity["id"])          # one key per activity
    assert key.origin == "activity" and access_keys.assistant_ids(db, key) == {a["own"]}
    assert not access_keys.opens(db, key, a["shared"])
    sql(db, f"UPDATE {db.table_prefix}lti_activities SET status='inactive' WHERE id=?", activity["id"])
    assert access_keys.assistant_ids(db, key) == set()


def test_a_file_evaluation_key_opens_its_evaluator(world):
    db, a, t = world["db"], world["a"], world["people"]["teacher"]
    activity = LtiActivityManager().configure_activity(f"eval-{world['tag']}", world["org_a"], [a["own"]], t["email"],
                                                       activity_name="Essay", activity_type="file_evaluation")
    sql(db, f"UPDATE {db.table_prefix}lti_activities SET setup_config=? WHERE id=?", json.dumps({"evaluator_id": a["shared"]}), activity["id"])
    assert access_keys.assistant_ids(db, access_keys.for_activity(db, activity["id"])) == {a["own"], a["shared"]}


# ---------------------------------------------------------------- the routes and the record

@pytest.fixture(scope="module")
def client():
    import main
    return TestClient(main.app, raise_server_exceptions=False)


def calls(db, key_id):
    return [dict(zip(("kind", "assistant_id", "outcome", "detail"), r)) for r in
            sql(db, f"SELECT kind, assistant_id, outcome, detail FROM {db.table_prefix}call_log WHERE key_id=? ORDER BY id", key_id)]


def test_the_model_list_takes_a_key_and_shows_what_it_opens(world, client):
    row, secret = issue(world, world["a"]["own"], world["a"]["shared"])
    for token in (config.LAMB_BEARER_TOKEN, "anything"):
        assert client.get("/v1/models", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    listed = client.get("/v1/models", headers={"Authorization": f"Bearer {secret}"})
    assert listed.status_code == 200
    assert "openai-version" not in listed.headers and listed.headers["x-request-id"].startswith("req_")
    assert {m["id"] for m in listed.json()["data"]} == {f"lamb_assistant.{world['a']['own']}", f"lamb_assistant.{world['a']['shared']}"}
    assert calls(world["db"], row["id"]) == [{"kind": "models", "assistant_id": None, "outcome": "completed", "detail": "2 listed"}]


def chat(client, secret, assistant, text="Hello"):
    return client.post("/v1/chat/completions", headers={"Authorization": f"Bearer {secret}"},
                       json={"model": f"lamb_assistant.{assistant}", "messages": [{"role": "user", "content": text}]})


def test_chat_with_a_key_is_recorded_and_refused_outside_it(world, client):
    row, secret = issue(world, world["a"]["own"])
    answered = chat(client, secret, world["a"]["own"], "private words that stay out of the log")
    assert answered.status_code == 200, answered.text[:300]
    refused = chat(client, secret, world["a"]["shared"])
    assert refused.status_code == 403
    assert chat(client, config.LAMB_BEARER_TOKEN, world["a"]["own"]).status_code == 401
    record = calls(world["db"], row["id"])
    assert record == [{"kind": "chat", "assistant_id": world["a"]["own"], "outcome": "completed", "detail": None},
                      {"kind": "chat", "assistant_id": world["a"]["shared"], "outcome": "refused",
                       "detail": "the key does not open this assistant"}]
    text = json.dumps(sql(world["db"], f"SELECT * FROM {world['db'].table_prefix}call_log WHERE key_id=?", row["id"]))
    assert "private words" not in text


def test_the_older_completion_route_takes_a_key_and_not_the_system_token(world, client):
    row, secret = issue(world, world["a"]["own"])
    body = {"messages": [{"role": "user", "content": "Hi"}]}
    assert client.post(f"/lamb/v1/completions/?assistant={world['a']['own']}", json=body,
                       headers={"Authorization": f"Bearer {config.LAMB_BEARER_TOKEN}"}).status_code == 401
    assert client.post(f"/lamb/v1/completions/?assistant={world['a']['shared']}", json=body,
                       headers={"Authorization": f"Bearer {secret}"}).status_code == 403
    assert client.post(f"/lamb/v1/completions/?assistant={world['a']['own']}", json=body,
                       headers={"Authorization": f"Bearer {secret}"}).status_code == 200
    assert [c["outcome"] for c in calls(world["db"], row["id"])] == ["refused", "completed"]


def test_a_stream_stopped_early_is_recorded_as_interrupted(world):
    from lamb.completions.main import run_lamb_assistant
    row, secret = issue(world, world["a"]["own"])
    key = access_keys.from_bearer(world["db"], secret)

    async def scenario():
        body = {"stream": True, "messages": [{"role": "user", "content": " ".join(f"w{i}" for i in range(40))}]}
        whole = await run_lamb_assistant(dict(body), world["a"]["own"], key=key)
        async for _ in whole.body_iterator:
            pass
        stopped = await run_lamb_assistant(dict(body), world["a"]["own"], key=key)
        pieces = stopped.body_iterator
        await pieces.__anext__()
        await pieces.aclose()
    asyncio.run(scenario())
    assert [c["outcome"] for c in calls(world["db"], row["id"])] == ["completed", "interrupted"]


def test_the_runner_refuses_a_call_without_a_key():
    from lamb.completions.main import run_lamb_assistant
    with pytest.raises(TypeError):
        asyncio.run(run_lamb_assistant({"messages": []}, 1))


def test_a_failed_request_sends_no_stack_trace_to_the_caller(world, client):
    from unittest.mock import patch
    import main
    row, secret = issue(world, world["a"]["own"])
    with patch.object(main, "run_lamb_assistant", side_effect=RuntimeError("/repo/backend/secret_path.py exploded")):
        failed = chat(client, secret, world["a"]["own"])
    assert failed.status_code == 500
    assert "Traceback" not in failed.text and "secret_path" not in failed.text and "exploded" not in failed.text


# ------------------------------------------------- an application's conversations, one store

def test_an_application_keeps_its_conversation_in_the_one_store(world, client):
    row, secret = issue(world, world["a"]["own"])
    other_row, other_secret = issue(world, world["a"]["own"])
    head = {"Authorization": f"Bearer {secret}"}
    model = f"lamb_assistant.{world['a']['own']}"
    made = client.post("/v1/conversations", headers=head, json={"model": model})
    assert made.status_code == 200
    cid = made.json()["id"]
    first = client.post("/v1/chat/completions", headers=head, json={
        "model": model, "conversation_id": cid, "messages": [{"role": "user", "content": "First question"}]})
    assert first.status_code == 200 and first.json()["conversation_id"] == cid
    rejected = client.post("/v1/chat/completions", headers=head, json={
        "model": model, "conversation_id": cid, "tools": [],
        "messages": [{"role": "user", "content": "Must not enter history"}]})
    assert rejected.status_code == 400 and rejected.json()["error"]["param"] == "tools"
    assert "Must not enter history" not in client.get(f"/v1/conversations/{cid}", headers=head).text
    streamed = client.post("/v1/chat/completions", headers=head, json={
        "model": model, "conversation_id": cid, "stream": True,
        "messages": [{"role": "user", "content": "A history the caller made up"},
                     {"role": "user", "content": "Second question"}]})
    assert streamed.status_code == 200 and streamed.text.rstrip().endswith("data: [DONE]")
    assert first.headers["x-request-id"] != streamed.headers["x-request-id"]
    for response in (first, streamed):
        assert not any(k.startswith(("x-ratelimit-", "openai-")) for k in response.headers)
    read = client.get(f"/v1/conversations/{cid}", headers=head)
    assert read.status_code == 200
    said = [(m["role"], m["content"].strip()) for m in read.json()["messages"]]
    assert said == [("user", "First question"), ("assistant", "First question"),
                    ("user", "Second question"), ("assistant", "Second question")]
    assert "system_prompt" not in read.text and "Teach." not in read.text
    # Another key, even of the same teacher, sees nothing of it.
    other = {"Authorization": f"Bearer {other_secret}"}
    assert client.get(f"/v1/conversations/{cid}", headers=other).status_code == 404
    assert client.post("/v1/chat/completions", headers=other, json={
        "model": model, "conversation_id": cid, "messages": [{"role": "user", "content": "Intrude"}]}).status_code == 404
    assert client.delete(f"/v1/conversations/{cid}", headers=other).status_code == 404
    assert [c["outcome"] for c in calls(world["db"], row["id"])] == ["completed", "completed"]
    assert client.delete(f"/v1/conversations/{cid}", headers=head).status_code == 200
    assert client.get(f"/v1/conversations/{cid}", headers=head).status_code == 404


def test_an_activitys_conversation_is_out_of_reach_of_any_api_key(world, client):
    from contextlib import closing as _closing
    from lamb import conversations
    db, t, a = world["db"], world["people"]["teacher"], world["a"]
    activity = LtiActivityManager().configure_activity(f"reach-{world['tag']}", world["org_a"], [a["own"]], t["email"],
                                                       activity_name="Reach")
    with _closing(db.get_connection()) as c, c:
        cid = conversations.new(c, db.table_prefix, access_keys.for_activity(db, activity["id"]), a["own"])
    row, secret = issue(world, a["own"])
    head = {"Authorization": f"Bearer {secret}"}
    assert client.get(f"/v1/conversations/{cid}", headers=head).status_code == 404
    assert client.delete(f"/v1/conversations/{cid}", headers=head).status_code == 404
