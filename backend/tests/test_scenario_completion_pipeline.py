"""Saved cases must exercise the same authorized completion as Creator chat (#327)."""
import json
from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import pytest

from lamb.completions import main as runner
from lamb.completions.connectors import openai
from tests.test_admin_keys import place


USAGE = {"prompt_tokens": 15, "completion_tokens": 4, "total_tokens": 19}
MESSAGES = [{"role": "user", "content": "print(2+2)"}]


@pytest.fixture
def case(place, monkeypatch):
    db, client = place["db"], place["client"]
    teacher, headers = place["people"]["member"]
    provider = {"enabled": True, "models": ["gpt-4o"], "default_model": "gpt-4o",
                "api_key": "test-provider", "base_url": "http://127.0.0.1:9/v1"}
    db.update_organization_config(teacher["organization_id"], {
        "setups": {"default": {"providers": {"openai": provider}}},
        "global_default_model": {"provider": "openai", "model": "gpt-4o"},
    })
    sent = []

    async def create(**params):
        sent.append(params)
        return SimpleNamespace(model_dump=lambda: {
            "id": "test", "model": params["model"], "object": "chat.completion", "created": 1,
            "usage": USAGE,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "Grade 8"},
                         "finish_reason": "stop"}],
        })
    sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(openai, "_get_openai_client", lambda *args, **kwargs: sdk)
    config = {"prompt_processor": "simple_augment", "rag_processor": "no_rag",
              "connector": "openai", "llm": "gpt-4o", "temperature": "lowest"}
    response = client.post("/creator/assistant/create_assistant", headers=headers, json={
        "name": "Scenario " + uuid4().hex[:8], "description": "Review a short program",
        "metadata": json.dumps(config), "system_prompt": "Grade a program.",
        "prompt_template": "Submission {user_input}"})
    assert response.status_code == 201, response.text[:200]
    aid = response.json()["assistant_id"]
    path = f"/creator/assistant/{aid}/tests"
    scenario = client.post(path + "/scenarios", headers=headers, json={"title": "Grade", "messages": MESSAGES})
    assert scenario.is_success, scenario.text[:200]
    body = {"scenario_id": scenario.json()["id"], "request_id": str(uuid4())}
    return SimpleNamespace(path=path, client=client, db=db, aid=aid, headers=headers,
                           teacher=teacher, body=body, sent=sent)


def calls(c):
    p = c.db.table_prefix
    with closing(c.db.get_connection()) as db:
        return [tuple(row) for row in db.execute(f"""
            SELECT k.origin, k.owner_user_id, l.outcome, l.total_tokens, l.conversation_id
              FROM {p}call_log l JOIN {p}access_keys k ON k.id=l.key_id
             WHERE l.assistant_id=? ORDER BY l.id""", (c.aid,))]


def test_saved_case_matches_creator_chat_without_saving_a_second_chat(case):
    c = case
    chat = c.client.post(f"/creator/assistant/{c.aid}/chat/completions", headers=c.headers,
                         json={"messages": MESSAGES, "stream": False})
    assert chat.is_success, chat.text[:200]
    first = c.client.post(c.path + "/run", headers=c.headers, json=c.body)
    assert first.is_success, first.text[:200]
    assert len(c.sent) == 2 and c.sent[0] == c.sent[1]
    result = first.json()
    assert result["response"] == "Grade 8" and result["token_usage"] == USAGE
    assert result["input_messages"] == MESSAGES
    traced = calls(c)
    assert len(traced) == 2 and traced[0][-1] and traced[1][-1] is None
    assert [r[:4] for r in traced] == [("creator_session", c.teacher["id"], "completed", 19)] * 2
    with closing(c.db.get_connection()) as db:
        for table, count in (("lamb_chats", 1), ("usage_logs", 2), ("assistant_test_runs", 1)):
            assert db.execute(f"SELECT count(*) FROM {c.db.table_prefix}{table} WHERE assistant_id=?",
                              (c.aid,)).fetchone()[0] == count
    saved = c.path + "/runs/" + result["id"]
    detail = c.client.get(saved, headers=c.headers).json()
    assert detail["output"]["usage"] == USAGE
    snapshot = detail["assistant_snapshot"]
    assert snapshot["system_prompt"] == "Grade a program."
    assert snapshot["connector"] == "openai" and snapshot["llm"] == "gpt-4o"
    if "temperature" in c.sent[0]:
        assert c.sent[0]["temperature"] == 0 and snapshot["temperature"] == "lowest"
    verdict = c.client.post(saved + "/evaluate", headers=c.headers, json={"verdict": "good"})
    assert verdict.is_success
    assert c.client.get(c.path + "/evaluations", headers=c.headers).json()[0]["verdict"] == "good"


@pytest.mark.parametrize("debug", [False, True])
def test_replay_preserves_the_run_summary_and_rejects_a_change_of_mode(case, debug):
    c = case
    body = dict(c.body, debug_bypass=debug)
    first = c.client.post(c.path + "/run", headers=c.headers, json=body)
    assert first.is_success, first.text[:180]
    assert c.client.post(c.path + "/run", headers=c.headers, json=body).json() == first.json()
    conflict = c.client.post(c.path + "/run", headers=c.headers, json=dict(body, debug_bypass=not debug))
    assert conflict.status_code == 409
    assert len(c.sent) == int(not debug) and len(calls(c)) == 1


@pytest.mark.parametrize("batch", [False, True])
def test_quota_refusal_is_traced_and_never_graded_as_an_answer(case, monkeypatch, batch):
    c = case
    monkeypatch.setattr(runner.db_manager, "check_assistant_quota", lambda aid, **_: False)
    reply = c.client.post(c.path + "/run", headers=c.headers, json={} if batch else c.body)
    if batch:
        assert reply.is_success and "quota" in reply.json()["runs"][0]["error"].lower()
    else:
        assert reply.status_code == 429 and "quota" in reply.text.lower()
    assert not c.sent and calls(c) == [("creator_session", c.teacher["id"], "refused", None, None)]
    assert c.client.get(c.path + "/runs", headers=c.headers).json() == []


def test_unexpected_error_is_safe_and_does_not_save_a_response(case, monkeypatch):
    c = case

    def broken(*args, **kwargs):
        raise RuntimeError("PRIVATE_PROVIDER_DETAIL")

    monkeypatch.setattr(runner, "process_completion_request", broken)
    result = c.client.post(c.path + "/run", headers=c.headers, json=c.body)
    assert result.status_code >= 500 and "PRIVATE_PROVIDER_DETAIL" not in result.text
    assert not c.sent and calls(c)[0][2] == "failed"
    assert c.client.get(c.path + "/runs", headers=c.headers).json() == []


def test_access_is_rechecked_when_the_key_is_used(case, monkeypatch):
    from lamb import access_keys
    from tests.access_key_fixture import closed_key

    c = case
    monkeypatch.setattr(access_keys, "for_creator", lambda db, auth: closed_key())
    reply = c.client.post(c.path + "/run", headers=c.headers, json=c.body)
    assert reply.status_code == 403
    assert not c.sent and c.client.get(c.path + "/runs", headers=c.headers).json() == []


@pytest.mark.parametrize("data", [
    {"error": {"message": "PRIVATE_PROVIDER_DETAIL"}},
    {"choices": []},
    {"choices": [{"message": None}]},
])
def test_bad_provider_reply_is_not_a_saved_run(case, data, monkeypatch):
    c = case

    async def create(**params):
        return SimpleNamespace(model_dump=lambda: data)

    sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(openai, "_get_openai_client", lambda *args, **kwargs: sdk)
    reply = c.client.post(c.path + "/run", headers=c.headers, json=c.body)
    assert reply.status_code == 502 and "PRIVATE_PROVIDER_DETAIL" not in reply.text
    assert c.client.get(c.path + "/runs", headers=c.headers).json() == []
