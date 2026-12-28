"""Storage, cancellation and charging through real call records with offline providers."""
import json
import time
import uuid
from contextlib import closing
from types import SimpleNamespace

import pytest

from lamb import access_keys, conversations, native_chat
from tests import test_student_uploads as files
from tests.test_conversations import enter, new_chat, place as chat, stored
from tests.test_student_uploads import place as uploads


def _fail_saving_answer(monkeypatch):
    append = conversations._append

    def fail(chat, key, role, content, **extra):
        if role == "assistant":
            raise OSError("Unwritable")
        append(chat, key, role, content, **extra)

    monkeypatch.setattr(conversations, "_append", fail)


@pytest.mark.asyncio
async def test_short_stream_agrees_with_its_call_record(chat, monkeypatch):
    """The provider runs out of bytes before a finish reason or a DONE event."""
    from lamb.completions import main as runner
    load = runner.load_and_validate_plugins

    async def cut_short(**kwargs):
        async def chunks():
            yield 'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
        return chunks()

    def plugins(config):
        processors, connectors, retrieval = load(config)
        return processors, {**connectors, "bypass": cut_short}, retrieval

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)
    _, api = enter(chat, "interrupted")
    cid = new_chat(chat, api)
    key = access_keys.for_activity(chat["db"], chat["activity"]["id"])
    events = await conversations.turn(chat["db"], key, cid, "Question", 0, uuid.uuid4())
    assert [event async for event in events][-1] == ("error", "interrupted")
    assert native_chat.selected_messages(stored(chat, cid)[0])[-1]["interrupted"]
    with closing(chat["db"].get_connection()) as conn:
        outcome = conn.execute(f"SELECT outcome FROM {chat['db'].table_prefix}call_log WHERE conversation_id=?",
                               (cid,)).fetchone()[0]
    assert outcome == "interrupted"


@pytest.mark.asyncio
async def test_offline_ollama_timeout_is_not_a_completed_answer(chat, monkeypatch):
    """Run the actual Ollama event generator with a local, deterministic transport timeout."""
    import asyncio
    from lamb.completions import main as runner
    from lamb.completions.connectors import ollama
    configured = SimpleNamespace(organization={"name": "example"}, get_global_default_model_config=lambda: {},
                                 get_provider_config=lambda _: {"base_url": "http://offline.invalid", "models": ["fixture"]})
    reached = []

    def timeout(*args, **kwargs):
        reached.append(True)
        raise asyncio.TimeoutError()

    monkeypatch.setattr(ollama, "OrganizationConfigResolver", lambda owner: configured)
    monkeypatch.setattr(ollama, "_get_ollama_session", lambda base: SimpleNamespace(post=timeout))
    monkeypatch.setattr(runner, "resolve_completion_config",
                        lambda _, config: {**config, "connector": "ollama", "llm": "fixture"})
    load = runner.load_and_validate_plugins

    def plugins(config):
        processors, connectors, retrieval = load({**config, "connector": "bypass"})
        return processors, {**connectors, "ollama": ollama.llm_connect}, retrieval

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)
    _, api = enter(chat, "timeout")
    cid = new_chat(chat, api)
    key = access_keys.for_activity(chat["db"], chat["activity"]["id"])
    events = await conversations.turn(chat["db"], key, cid, "Question", 0, uuid.uuid4())
    end = [event async for event in events][-1]
    assert reached == [True]
    with closing(chat["db"].get_connection()) as conn:
        outcome = conn.execute(f"SELECT outcome FROM {chat['db'].table_prefix}call_log WHERE conversation_id=?",
                               (cid,)).fetchone()[0]
    line = native_chat.selected_messages(stored(chat, cid)[0])
    assert (end, outcome, line) == (("error", "interrupted"), "failed", [])


@pytest.mark.asyncio
async def test_cancellation_during_connector_setup_closes_the_call(chat, monkeypatch):
    """Cancel the actual task while it is waiting for its stream, before the first delta."""
    import asyncio
    from lamb.completions import main as runner

    ready = asyncio.Event()
    load = runner.load_and_validate_plugins

    async def waiting(**kwargs):
        ready.set()
        await asyncio.Event().wait()

    def plugins(config):
        processors, connectors, retrieval = load(config)
        return processors, {**connectors, "bypass": waiting}, retrieval

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)
    _, api = enter(chat, "cancel-setup")
    cid = new_chat(chat, api)
    key = access_keys.for_activity(chat["db"], chat["activity"]["id"])
    worker = asyncio.create_task(conversations.turn(chat["db"], key, cid, "Question", 0, uuid.uuid4()))
    try:
        await asyncio.wait_for(ready.wait(), timeout=5)
    finally:
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker
    assert stored(chat, cid)[2] is None
    with closing(chat["db"].get_connection()) as conn:
        results = conn.execute(f"SELECT outcome FROM {chat['db'].table_prefix}call_log WHERE conversation_id=?",
                               (cid,)).fetchall()
    assert [r[0] for r in results] == ["interrupted"]


@pytest.mark.asyncio
@pytest.mark.parametrize("elapsed", [299, 301])
async def test_done_means_a_live_slow_answer_survived_reload(chat, monkeypatch, elapsed):
    """One reader still receives the stream. Another view has loaded the current revision."""
    from fastapi import HTTPException
    clock = [int(time.time())]
    monkeypatch.setattr(conversations, "NOW", lambda: clock[0])
    _, api = enter(chat, "slow-reply-" + str(elapsed))
    cid = new_chat(chat, api)
    key = access_keys.for_activity(chat["db"], chat["activity"]["id"])
    first = await conversations.turn(chat["db"], key, cid, "One", 0, uuid.uuid4())
    assert (await anext(first))[0] == "delta"
    clock[0] += elapsed
    revision = stored(chat, cid)[1]
    try:
        second = await conversations.turn(chat["db"], key, cid, "Two", revision, uuid.uuid4())
    except HTTPException as problem:
        assert problem.status_code == 409
        second = None
    terminal = [event async for event in first][-1]
    if second is not None:
        assert [event async for event in second][-1] == ("done", None)
    line = native_chat.selected_messages(stored(chat, cid)[0])
    answers = [m["content"].strip() for m in line if m["role"] == "assistant"]
    if terminal[0] == "done":
        assert "One" in answers
    else:
        assert terminal[0] == "error" and elapsed >= conversations.LEASE_SECONDS


@pytest.mark.parametrize("mode", ["text", "picture", "picture_timeout", "fallback", "save_error", "fallback_sync", "unpriced", "short_sdk"])
def test_accounting_for_the_served_model_and_image_result(uploads, monkeypatch, mode):
    """Real OpenAI connector and LAMB call log. Only the SDK client and its settings are local doubles."""
    import httpx
    from lamb.completions import main as runner
    from lamb.completions.connectors import openai as connector

    preferred, fallback = "gpt-4.1", "gpt-4.1-mini"
    if mode == "unpriced":
        preferred = "offline-unknown-model"
    config = {"enabled": True, "api_key": "inert-for-double", "base_url": "http://offline.invalid/v1",
              "models": [preferred, fallback], "default_model": fallback}
    resolver = SimpleNamespace(organization={"name": "example"}, get_provider_config=lambda _: config,
                               default_model_on=lambda _: fallback)
    monkeypatch.setattr(connector, "OrganizationConfigResolver", lambda owner: resolver)
    monkeypatch.setattr(runner, "resolve_completion_config",
                        lambda _, settings: {**settings, "connector": "openai", "llm": preferred})
    received = []

    async def create(**params):
        picture = connector.has_images_in_messages(params["messages"])
        received.append((params["model"], picture))
        if mode == "picture_timeout":
            raise TimeoutError("fixture timeout")
        if mode.startswith("fallback") and params["model"] == preferred:
            raise connector.APIConnectionError(request=httpx.Request("POST", "http://offline.invalid/v1"))

        usage = {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125}
        if not params["stream"]:
            return SimpleNamespace(model_dump=lambda: {"choices": [{"message": {"content": "Answer"}}],
                                                       "model": params["model"], "usage": usage})
        assert params["stream_options"]["include_usage"] is True

        async def chunks():
            def event():
                return json.dumps({"model": params["model"], "usage": usage,
                                   "choices": [{"delta": {"content": "Answer"}, "finish_reason": None if mode == "short_sdk" else "stop"}]})
            yield SimpleNamespace(usage=SimpleNamespace(**usage), model_dump_json=event)
        return chunks()

    mock_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(connector, "_get_openai_client", lambda *args: mock_client)
    db = uploads["db"]
    with closing(db.get_connection()) as conn:
        old_calls = conn.execute(f"SELECT COALESCE(MAX(rowid),0) FROM {db.table_prefix}call_log").fetchone()[0]
        old_usage = conn.execute(f"SELECT COALESCE(MAX(rowid),0) FROM {db.table_prefix}usage_logs").fetchone()[0]
    api = files.enter(uploads, "cost-" + mode)
    cid = files.new_chat(uploads, api)
    picture = mode.startswith("picture")
    attached = [files.attach(uploads, api, cid, "leaf.png", files.PNG).json()["id"]] if picture else []
    if mode == "save_error":
        _fail_saving_answer(monkeypatch)
    if mode == "fallback_sync":
        import asyncio
        key = access_keys.for_activity(uploads["db"], uploads["activity"]["id"])
        response = asyncio.run(runner.run_lamb_assistant(
            {"messages": [{"role": "user", "content": "Question"}], "stream": False}, uploads["sees"], key=key))
        assert response.status_code == 200 and "served_model" not in json.loads(response.body)
    else:
        response, _ = files.send(uploads, api, cid, "Question", attached)
    expected = [(preferred, picture)] + ([(fallback, False)] if mode.startswith("fallback") else [])
    assert received == expected
    with closing(db.get_connection()) as conn:
        rows = conn.execute(f"""SELECT outcome,model,total_tokens,cost_usd FROM {db.table_prefix}call_log
                             WHERE assistant_id=? AND rowid>?""", (uploads["sees"], old_calls)).fetchall()
        charges = conn.execute(f"""SELECT model_name, usage_data FROM {db.table_prefix}usage_logs
                                    WHERE assistant_id=? AND rowid>?""", (uploads["sees"], old_usage)).fetchall()
    assert len(rows) == 1
    outcome, model, total, price = rows[0]
    messages = uploads["client"].get(f"{api}/chats/{cid}").json()["messages"]
    if mode == "picture_timeout":
        assert (outcome, messages, charges) == ("failed", [], [])
        assert json.loads(response.text.splitlines()[-1]) == {"error": "interrupted"}
        assert uploads["client"].get(f"{api}/chats/{cid}").json()["attachments"][0]["message_id"] == ""
        assert "fixture timeout" not in response.text
        return
    if mode == "save_error":
        assert len(messages) == 1 and '"done":true' not in response.text
        assert json.loads(response.text.splitlines()[-1]) == {"error": "interrupted"}
        assert stored(uploads, cid)[2] is None
    elif mode == "short_sdk":
        assert messages[-1]["interrupted"] is True
        assert json.loads(response.text.splitlines()[-1]) == {"error": "interrupted"}
    elif mode != "fallback_sync":
        assert response.status_code == 200 and messages[-1]["content"] == "Answer"
    served = expected[-1][0]
    # Seed prices per million in migration 20. 100 input tokens and 25 output tokens.
    cost = 0.00008 if served == fallback else 0.0004
    assert [(row[0], json.loads(row[1])["total_tokens"]) for row in charges] == [(served, 125)]
    assert outcome == ("failed" if mode in {"save_error", "short_sdk"} else "completed")
    if mode == "unpriced":
        assert (model, total, price) == (served, 125, None)
        return
    assert (model, total, price) == (served, 125, pytest.approx(cost)), (
        f"Observed {outcome} / {model} / {total} tokens / {price} USD. Expected {served} / 125 tokens / {cost} USD."
    )


def _start(chat, subject):
    _, api = enter(chat, subject)
    cid = new_chat(chat, api)
    return cid, access_keys.for_activity(chat["db"], chat["activity"]["id"])


def _outcomes(chat, cid):
    with closing(chat["db"].get_connection()) as conn:
        return [r[0] for r in conn.execute(
            f"SELECT outcome FROM {chat['db'].table_prefix}call_log WHERE conversation_id=? ORDER BY rowid", (cid,))]


@pytest.mark.asyncio
async def test_close_before_reading_any_answer(chat):
    cid, key = _start(chat, "immediate-stop")
    events = await conversations.turn(chat["db"], key, cid, "Question", 0, uuid.uuid4())
    await events.aclose()
    saved, revision, pending, _ = stored(chat, cid)
    assert revision == 1 and pending is None
    assert [m["role"] for m in native_chat.selected_messages(saved)] == ["user"]
    assert _outcomes(chat, cid) == ["interrupted"]


@pytest.mark.asyncio
async def test_active_writer_renews_until_answer_finishes(chat, monkeypatch):
    from fastapi import HTTPException
    clock = [int(time.time())]
    monkeypatch.setattr(conversations, "NOW", lambda: clock[0])
    cid, key = _start(chat, "slow-and-active")
    first = await conversations.turn(chat["db"], key, cid, "One two three", 0, uuid.uuid4())
    for _ in range(2):
        clock[0] += conversations.LEASE_SECONDS - 1
        assert (await anext(first))[0] == "delta"
    with pytest.raises(HTTPException) as problem:
        await conversations.turn(chat["db"], key, cid, "Next", stored(chat, cid)[1], uuid.uuid4())
    assert problem.value.status_code == 409
    assert [event async for event in first][-1] == ("done", None)
    assert _outcomes(chat, cid) == ["completed"]


@pytest.mark.asyncio
@pytest.mark.parametrize("event, result", [
    ('{"choices":[{"delta":{},"finish_reason":"stop"}]}', "interrupted"),
    ('{"choices":[{"delta":{"content":"partial"},"finish_reason":"length"}]}', "interrupted"),
    ('{"error":{"message":"private detail"}}', "failed"),
    ('{"choices":', "failed"),
])
async def test_unusable_answer_does_not_finish_the_turn(chat, monkeypatch, event, result):
    from lamb.completions import main as runner

    async def stream(**kwargs):
        async def chunks():
            yield "data: " + event + "\n\ndata: [DONE]\n\n"
        return chunks()

    load = runner.load_and_validate_plugins

    def plugins(config):
        processors, connectors, retrieval = load(config)
        return processors, {**connectors, "bypass": stream}, retrieval

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)
    cid, key = _start(chat, "no-answer")
    events = await conversations.turn(chat["db"], key, cid, "Question", 0, uuid.uuid4())
    received = [item async for item in events]
    assert received[-1] == ("error", "interrupted")
    assert _outcomes(chat, cid) == [result]
    saved, _, pending, _ = stored(chat, cid)
    assert "private detail" not in json.dumps([received, saved]) and pending is None
    line = native_chat.selected_messages(saved)
    if '"error"' in event:
        assert line == []
    else:
        assert len(line) == 1 or line[-1].get("interrupted") is True
