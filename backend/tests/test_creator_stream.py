"""A saved Creator reply and its call log must agree, including after disconnection."""
import asyncio
import json
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from creator_interface import learning_assistant_proxy as proxy
from creator_interface.chats_router import parse_messages_from_chat
from lamb.completions import main as runner
from tests.test_creator_attachments import school


def delta(text):
    return 'data: ' + json.dumps({"choices": [{"delta": {"content": text}}]}, ensure_ascii=False) + '\n\n'


DONE = 'data: [DONE]\n\n'
STOP = 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'


def use_provider(monkeypatch, stream):
    load = runner.load_and_validate_plugins

    async def connect(**kwargs):
        return stream()

    def plugins(config):
        processors, connectors, retrieval = load(config)
        return processors, {**connectors, "bypass": connect}, retrieval

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)


def sent(school):
    return school["client"].post(school["url"] + "/completions", headers=school["teacher"],
                                  json={"messages": [{"role": "user", "content": "Question"}], "stream": True})


def saved(school, cid):
    db = school["db"]
    with closing(db.get_connection()) as c:
        row, = c.execute(f"SELECT outcome, detail FROM {db.table_prefix}call_log WHERE conversation_id=?",
                         (cid,)).fetchall()
    return parse_messages_from_chat(db.get_lamb_chat(cid)["chat"]), row


@pytest.mark.parametrize("tail, outcome", [
    ([STOP, DONE], "completed"), ([STOP], "completed"), ([DONE], "completed"),
    ([], "interrupted"), (['data: {"choices":'], "interrupted"),
    (['data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n', DONE], "interrupted"),
    (['data: {"error":{"message":"private diagnostic"}}\n\n', DONE], "failed"),
    ([RuntimeError("private diagnostic")], "failed"),
])
def test_creator_history_marks_only_a_finished_reply_complete(school, monkeypatch, tail, outcome):
    async def reply():
        yield 'data: {"choices":[],"prompt_context":{"opaque":1}}\n\n'
        yield delta("Count ")
        for part in tail:
            if isinstance(part, Exception):
                raise part
            yield part

    use_provider(monkeypatch, reply)
    response = sent(school)
    assert response.status_code == 200
    cid = response.headers["X-Chat-Id"]
    messages, (state, detail) = saved(school, cid)
    assert [m["content"] for m in messages] == ["Question", "Count "]
    assert bool(messages[-1].get("interrupted")) is (outcome != "completed")
    assert state == outcome and "private diagnostic" not in str(detail)
    history = school["client"].get(f"/creator/chats/{cid}", headers=school["teacher"])
    assert history.json()["messages"][-1]["interrupted"] is (outcome != "completed")
    analytics = school["client"].get(f"/creator/analytics/assistant/{school['aid']}/chats/{cid}",
                                     headers=school["teacher"])
    assert bool(analytics.json()["messages"][-1].get("interrupted")) is (outcome != "completed")


def test_utf8_split_across_reads_and_multiple_events_per_chunk(school, monkeypatch):
    async def reply():
        raw = (delta("à") + delta("rea") + STOP + DONE).replace('\n', '\r\n').encode()
        i = raw.index('à'.encode()) + 1
        for part in (raw[:3], raw[3:i], raw[i:i+5], raw[i+5:]):
            yield part

    use_provider(monkeypatch, reply)
    response = sent(school)
    messages, (outcome, _) = saved(school, response.headers["X-Chat-Id"])
    assert [m["content"] for m in messages] == ["Question", "àrea"]
    assert outcome == "completed" and not messages[-1].get("interrupted")


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnect", ["aclose", "cancel", "send"])
async def test_disconnect_saves_the_last_delivered_delta_and_closes_the_provider(school, monkeypatch, disconnect):
    closed, waiting = asyncio.Event(), asyncio.Event()

    async def reply():
        try:
            yield delta("One")
            waiting.set()
            await asyncio.Event().wait()
        finally:
            closed.set()

    use_provider(monkeypatch, reply)
    teacher = school["db"].get_creator_user_by_email(runner.get_assistant_details(school["aid"]).owner)
    auth = SimpleNamespace(user=teacher, organization={"id": school["org"]}, can_access_assistant=Mock(return_value="owner"))
    request = SimpleNamespace(json=AsyncMock(return_value={"stream": True,
                             "messages": [{"role": "user", "content": "Question"}]}))
    response = await proxy.proxy_assistant_chat(school["aid"], request, auth)
    if disconnect == "send":
        async def send(event):
            if event["type"] == "http.response.body":
                raise OSError("disconnected")

        with pytest.raises(OSError):
            await response.stream_response(send)
    else:
        body = response.body_iterator
        assert await anext(body) == delta("One")
        if disconnect == "cancel":
            task = asyncio.create_task(anext(body))
            await asyncio.wait_for(waiting.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        await body.aclose()
    messages, (outcome, _) = saved(school, response.headers["X-Chat-Id"])
    assert closed.is_set() and outcome == "interrupted"
    assert [m["content"] for m in messages] == ["Question", "One"]
    assert messages[-1]["interrupted"] is True


def test_no_fabricated_answer_on_provider_error(school, monkeypatch):
    async def reply():
        yield 'data: {"choices":[]}\n\n'
        raise ValueError("private diagnostic")

    use_provider(monkeypatch, reply)
    response = sent(school)
    assert "private diagnostic" not in response.text
    messages, (outcome, _) = saved(school, response.headers["X-Chat-Id"])
    assert [m["role"] for m in messages] == ["user"]
    assert outcome == "failed"


@pytest.mark.parametrize("raises", [False, True])
def test_storage_failure_is_not_counted_as_a_success(school, monkeypatch, raises):
    async def reply():
        yield delta("A reply")
        yield DONE

    use_provider(monkeypatch, reply)
    store = Mock(side_effect=OSError("private diagnostic") if raises else None, return_value=None)
    monkeypatch.setattr(proxy.chats_service, "add_assistant_response", store)
    response = sent(school)
    messages, record = saved(school, response.headers["X-Chat-Id"])
    assert [m["role"] for m in messages] == ["user"]
    assert tuple(record) == ("failed", "save_failed")
    store.assert_called_once()


def test_two_tabs_finish_in_reverse_order_without_swapping_answers(school):
    db = school["db"]
    teacher = db.get_creator_user_by_email(runner.get_assistant_details(school["aid"]).owner)
    service = proxy.chats_service
    first = service.add_user_message_and_create_if_needed(teacher["id"], school["aid"], "First")
    cid = first["chat_id"]
    second = service.add_user_message_and_create_if_needed(teacher["id"], school["aid"], "Second", cid)
    assert service.add_assistant_response(cid, "Second reply", reply_to=second["message_id"])
    assert service.add_assistant_response(cid, "Start of first", interrupted=True, reply_to=first["message_id"])
    assert not service.add_assistant_response(cid, "Duplicate", reply_to=first["message_id"])
    assert not service.add_assistant_response(cid, "Other", reply_to="unknown")
    messages = parse_messages_from_chat(db.get_lamb_chat(cid)["chat"])
    assert [m["content"] for m in messages] == ["First", "Start of first", "Second", "Second reply"]
    assert [m.get("interrupted", False) for m in messages] == [False, True, False, False]


def test_an_independent_temporary_chat_has_no_persisted_copy(school, monkeypatch):
    async def reply():
        yield delta("Work in progress")
        yield DONE

    use_provider(monkeypatch, reply)
    save = Mock(side_effect=AssertionError("Temporary chat must not be stored"))
    monkeypatch.setattr(proxy.chats_service, "add_assistant_response", save)
    response = school["client"].post(school["url"] + "/completions", headers=school["teacher"],
                                     json={"messages": [{"role": "user", "content": "Question"}],
                                           "stream": True, "persist_chat": False})
    assert response.status_code == 200 and "Work in progress" in response.text
    assert "X-Chat-Id" not in response.headers
    save.assert_not_called()
