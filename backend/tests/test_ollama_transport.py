"""Send authenticated requests through the real completion stack to the Ollama HTTP boundary."""
import asyncio
import json
import socket
from types import SimpleNamespace

import aiohttp
import httpx
import pytest

from lamb.completions.connectors import ollama
from tests.test_access_keys import BYPASS, calls, client, issue, sql, world
from tests.test_student_uploads import place as uploads


class Reply:
    mode = "ok"

    def __init__(self):
        self.payloads = []

    def post(self, url, json, *, timeout=None):
        assert url.endswith("/api/chat")
        self.payloads.append(json)
        return self

    async def __aenter__(self):
        if self.mode == "timeout":
            raise asyncio.TimeoutError("private diagnostic")
        if self.mode == "offline":
            raise aiohttp.ClientConnectionError("private diagnostic")
        return self

    async def __aexit__(self, *exc):
        pass

    def raise_for_status(self):
        if self.mode == "http":
            raise aiohttp.ClientError("private diagnostic")

    async def json(self):
        if self.mode == "unexpected":
            raise RuntimeError("private diagnostic")
        if self.mode == "error":
            return {"error": "private diagnostic", "done": True}
        if self.mode == "bad":
            return ["private diagnostic"]
        message = {"empty": "", "blank": "   ", "wrong": 42}.get(self.mode, "Answer")
        return {"message": {"role": "assistant", "content": message},
                "done": self.mode != "short", "done_reason": "stop",
                "prompt_eval_count": 11, "eval_count": 7}

    @property
    def content(self):
        async def chunks():
            if self.mode in {"partial", "partial-timeout"}:
                yield b'{"message":{"content":"Half an answer"},"done":false}\n'
                if self.mode == "partial-timeout":
                    raise asyncio.TimeoutError("private diagnostic")
                yield b'{"error":"private diagnostic"}\n'
                return
            yield json.dumps(await self.json()).encode() + b"\n"
        return chunks()


def configure(world, url="http://127.0.0.1:9"):
    db, aid = world["db"], world["a"]["own"]
    provider = {"enabled": True, "models": ["fixture"], "default_model": "fixture",
                "base_url": url}
    db.update_organization_config(world["org_a"], {
        "features": {"api_access": True},
        "setups": {"default": {"providers": {"ollama": provider},
                               "global_default_model": {"provider": "ollama", "model": "fixture"}}},
    })
    config = dict(json.loads(BYPASS), connector="ollama", llm="fixture")
    sql(db, f"UPDATE {db.table_prefix}assistants SET api_callback=? WHERE id=?", json.dumps(config), aid)
    key, secret = issue(world, aid)
    return SimpleNamespace(db=db, aid=aid, key=key, model=f"lamb_assistant.{aid}",
                           headers={"Authorization": "Bearer " + secret})


@pytest.fixture
def local(world, client, monkeypatch):
    site = configure(world)
    site.http = Reply()
    monkeypatch.setattr(ollama, "_get_ollama_session", lambda base: site.http)

    def send(text="Question", **kwargs):
        return client.post("/v1/chat/completions", headers=site.headers, json={
            "model": site.model, "messages": [{"role": "user", "content": text}], **kwargs})

    site.send = send
    return site


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines()
            if line.startswith("data: ") and line != "data: [DONE]"]


@pytest.mark.asyncio
async def test_real_refused_connection(world, client, monkeypatch):
    # Reserve the port without listening. The test only talks to its own loopback.
    with socket.socket() as port:
        port.bind(("127.0.0.1", 0))
        site = configure(world, f"http://127.0.0.1:{port.getsockname()[1]}")
        sessions = {}
        monkeypatch.setattr(ollama, "_ollama_sessions", sessions)
        try:
            transport = httpx.ASGITransport(app=client.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as api:
                res = await api.post("/v1/chat/completions", headers=site.headers, json={
                    "model": site.model, "messages": [{"role": "user", "content": "Question"}]})
        finally:
            for session in sessions.values():
                await session.close()
    assert res.status_code == 502 and res.json()["error"]["type"] == "provider_error"
    assert "127.0.0.1" not in res.text


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("mode", ["offline", "http", "timeout", "error", "unexpected", "short",
                                   "bad", "blank", "empty", "wrong", "ok"])
def test_error_or_completion(local, stream, mode):
    local.http.mode = mode
    response = local.send(stream=stream)
    assert len(local.http.payloads) == 1
    assert "private diagnostic" not in response.text and "[Ollama Error]" not in response.text
    if mode == "ok":
        assert response.status_code == 200 and "Answer" in response.text
        if stream:
            assert events(response)[-1]["choices"][0]["finish_reason"] == "stop"
            assert response.text.rstrip().endswith("data: [DONE]")
        else:
            assert response.json()["choices"][0]["message"]["content"] == "Answer"
    elif stream:
        assert response.status_code == 200
        assert events(response)[-1]["error"]["type"] == "provider_error"
        assert not any(c["finish_reason"] for e in events(response) for c in e.get("choices", []))
        assert "[DONE]" not in response.text
    else:
        assert response.status_code == (504 if mode == "timeout" else 502)
        assert response.json()["error"]["type"] == "provider_error"
    assert [r["outcome"] for r in calls(local.db, local.key["id"])] == [
        "completed" if mode == "ok" else "failed"]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("mode", ["partial", "partial-timeout", "timeout", "offline"])
def test_failed_turn_is_absent_and_next_question_uses_only_previous_success(local, client, stream, mode):
    cid = client.post("/v1/conversations", headers=local.headers, json={"model": local.model}).json()["id"]

    def saved():
        return client.get("/v1/conversations/" + cid, headers=local.headers).json()["messages"]

    assert local.send("Earlier", conversation_id=cid).status_code == 200
    before = saved()
    assert len(before) == 2
    local.http.mode = mode
    result = local.send("Failed question", stream=stream, conversation_id=cid)
    assert "private diagnostic" not in result.text
    if stream:
        assert events(result)[-1].get("error") and "[DONE]" not in result.text
    else:
        assert result.status_code == (504 if "timeout" in mode else 502)
        assert result.json().get("error")
    assert saved() == before
    local.http.mode = "ok"
    assert local.send("Continue", conversation_id=cid).status_code == 200
    history = json.dumps(local.http.payloads[-1]["messages"])
    assert "Earlier" in history and "Continue" in history
    assert "Half an answer" not in history and "Failed question" not in history
    assert len(saved()) == 4


def test_student_can_retry_the_same_file_after_a_timeout(uploads, monkeypatch):
    from tests.test_student_uploads import attach, enter, new_chat, send

    db, aid = uploads["db"], uploads["blind"]
    provider = {"enabled": True, "models": ["fixture"], "default_model": "fixture",
                "base_url": "http://127.0.0.1:9"}
    db.update_organization_config(uploads["org"], {
        "features": {"student_uploads": True},
        "setups": {"default": {"providers": {"ollama": provider}}},
    })
    config = dict(json.loads(BYPASS), connector="ollama", llm="fixture")
    sql(db, f"UPDATE {db.table_prefix}assistants SET api_callback=? WHERE id=?", json.dumps(config), aid)
    upstream = Reply()
    monkeypatch.setattr(ollama, "_get_ollama_session", lambda base: upstream)
    api = enter(uploads, "local-test-student")
    cid = new_chat(uploads, api, "blind")
    token = attach(uploads, api, cid, "retry.txt", b"Worksheet 42").json()["id"]

    def saved():
        return uploads["client"].get(f"{api}/chats/{cid}").json()

    upstream.mode = "partial-timeout"
    failure, _ = send(uploads, api, cid, "Unanswered", [token])
    assert json.loads(failure.text.splitlines()[-1]) == {"error": "interrupted"}
    assert saved()["messages"] == [] and saved()["attachments"][0]["message_id"] == ""
    upstream.mode = "ok"
    response, request_id = send(uploads, api, cid, "Try again", [token])
    assert json.loads(response.text.splitlines()[-1]) == {"done": True}
    assert [m["role"] for m in saved()["messages"]] == ["user", "assistant"]
    assert saved()["attachments"][0]["message_id"] == request_id
    sent = json.dumps(upstream.payloads[-1]["messages"])
    assert sent.count("Worksheet 42") == 1 and "Try again" in sent and "Unanswered" not in sent
