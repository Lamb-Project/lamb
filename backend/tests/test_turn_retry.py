"""A provider rejection is safe to retry. An interrupted exchange remains visible."""
import json
from contextlib import closing

import httpx
import pytest

from lamb.completions import main as runner
from lamb.completions.connectors import ollama
from tests import test_student_uploads as files
from tests.test_access_keys import client, world
from tests.test_ollama_transport import local
from tests.test_student_uploads import place as uploads


def simulate(monkeypatch, mode):
    calls = []
    load = runner.load_and_validate_plugins

    async def connect(**kwargs):
        calls.append(kwargs["messages"])
        if len(calls) == 1 and mode == "before":
            raise TimeoutError("private diagnostic")

        async def chunks():
            text = "Part of a reply" if len(calls) == 1 else "Saved answer"
            yield 'data: ' + json.dumps({"choices": [{"delta": {"content": text}}]}) + '\n\n'
            if len(calls) == 1:
                if mode == "event":
                    yield 'data: {"error":{"message":"private diagnostic"}}\n\n'
                    return
                if mode == "transport":
                    raise httpx.ReadTimeout("private diagnostic")
                if mode == "rejected":
                    raise RuntimeError("private diagnostic")
            yield 'data: [DONE]\n\n'

        return chunks()

    def plugins(config):
        processors, connectors, retrieval = load(config)
        return processors, {**connectors, "bypass": connect, "ollama": connect}, retrieval

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)
    return calls


@pytest.mark.parametrize("mode", ["before", "event", "transport", "rejected"])
def test_failed_classroom_stream_preserves_draft_and_attachment(uploads, monkeypatch, mode):
    calls = simulate(monkeypatch, mode)
    api = files.enter(uploads, "paused")
    cid = files.new_chat(uploads, api, "blind")
    token = files.attach(uploads, api, cid, "proof.txt", b"Worksheet 42").json()["id"]

    def detail():
        return uploads["client"].get(f"{api}/chats/{cid}").json()

    response, _ = files.send(uploads, api, cid, "First try", [token])
    assert "private diagnostic" not in response.text
    original = detail()
    assert original["messages"] == []
    assert original["attachments"][0]["message_id"] == ""
    assert original["revision"] > 0
    assert not original["answer_pending"]
    # The unsent question is the student's draft. It is not left as the title that teachers read.
    assert "First try" not in uploads["client"].get(f"{api}/history").text
    completed, mid = files.send(uploads, api, cid, "Try again", [token])
    assert json.loads(completed.text.splitlines()[-1]) == {"done": True}
    assert [m["content"] for m in detail()["messages"]] == ["Try again", "Saved answer"]
    assert "Try again" in uploads["client"].get(f"{api}/history").text
    assert detail()["attachments"][0]["message_id"] == mid
    sent = json.dumps(calls[-1])
    assert "First try" not in sent and "Part of a reply" not in sent and sent.count("Worksheet 42") == 1
    db = uploads["db"]
    with closing(db.get_connection()) as conn:
        recorded = conn.execute(f"SELECT outcome FROM {db.table_prefix}call_log WHERE conversation_id=? ORDER BY rowid",
                                (cid,)).fetchall()
    assert [row[0] for row in recorded] == ["failed", "completed"]


@pytest.mark.parametrize("mode, status", [("before", 504), ("transport", 504), ("rejected", 502)])
def test_saved_api_returns_safe_failure_and_can_continue(client, local, monkeypatch, mode, status):
    calls = simulate(monkeypatch, mode)
    cid = client.post("/v1/conversations", headers=local.headers, json={"model": local.model}).json()["id"]
    response = local.send("First try", conversation_id=cid)
    assert response.status_code == status and response.json()["error"]["type"] == "provider_error"
    assert response.json()["error"]["code"] == ("provider_timeout" if status == 504 else "provider_error")
    assert response.json()["conversation_id"] == cid and "private diagnostic" not in response.text
    assert local.send("Try again", conversation_id=cid).status_code == 200
    assert "First try" not in json.dumps(calls[-1])


def test_ollama_limits_idle_time_without_capping_a_progressing_stream(local, monkeypatch):
    timeouts = []
    send = local.http.post

    def post(url, json, *, timeout=None):
        timeouts.append(timeout)
        return send(url, json)

    monkeypatch.setattr(local.http, "post", post)
    assert local.send("Stream", stream=True).status_code == 200
    assert local.send("Wait", stream=False).status_code == 200
    live, single = timeouts
    assert live.total is None
    assert live.connect == live.sock_read == ollama.app_config.OLLAMA_REQUEST_TIMEOUT
    assert single is None


@pytest.mark.asyncio
async def test_history_only_marks_the_current_writer_pending(uploads, monkeypatch):
    from uuid import uuid4

    from lamb import access_keys, conversations

    api = files.enter(uploads, "paused-reader")
    cid = files.new_chat(uploads, api, "blind")
    key = access_keys.for_activity(uploads["db"], uploads["activity"]["id"])
    clock = [1_800_000_000]
    monkeypatch.setattr(conversations, "NOW", lambda: clock[0])

    def detail():
        state = uploads["client"].get(f"{api}/chats/{cid}").json()
        assert "pending_key" not in state and "pending_since" not in state
        return state

    assert not detail()["answer_pending"]
    events = await conversations.turn(uploads["db"], key, cid, "Question", 0, uuid4())
    try:
        assert detail()["answer_pending"]
        assert [x["content"] for x in detail()["messages"]] == ["Question"]
        clock[0] += conversations.LEASE_SECONDS
        assert not detail()["answer_pending"]
    finally:
        await events.aclose()
    assert not detail()["answer_pending"]


@pytest.mark.parametrize("stream", [False, True])
def test_internal_failure_never_echoes_a_private_diagnostic(local, stream, monkeypatch, caplog):
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic-student@example.test")

    monkeypatch.setattr(runner, "process_completion_request", fail)
    response = local.send("Start", stream=stream)
    assert response.status_code == 500
    assert "synthetic-student@example.test" not in response.text + caplog.text
    data = json.loads(response.text.removeprefix("data: "))
    assert data["error"]["type"] == "internal_server_error"
    assert "[DONE]" not in response.text


def test_a_refused_question_stays_a_draft_and_leaves_no_title(uploads, monkeypatch):
    from starlette.responses import Response
    api = files.enter(uploads, "refused")
    cid = files.new_chat(uploads, api, "blind")
    token = files.attach(uploads, api, cid, "proof.txt", b"Worksheet 42").json()["id"]

    async def refuse(*_, **__):
        return Response(status_code=429)

    with monkeypatch.context() as patch:
        patch.setattr(runner, "run_lamb_assistant", refuse)
        response, _ = files.send(uploads, api, cid, "First try", [token])
    assert response.status_code == 502
    chat = uploads["client"].get(f"{api}/chats/{cid}").json()
    assert chat["messages"] == [] and not chat["answer_pending"]
    assert chat["attachments"][0]["message_id"] == ""
    assert "First try" not in uploads["client"].get(f"{api}/history").text
