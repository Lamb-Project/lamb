"""The diagnostic echo belongs to the requesting user only."""
import json
import uuid

import pytest

from lamb.completions.connectors import bypass
from tests.test_conversations import enter, new_chat, place


def test_a_native_chat_returns_the_message_without_logging_it(place, capfd, caplog):
    _, api = enter(place, "private-echo")
    chat = new_chat(place, api)
    marker = "fieldwork-" + uuid.uuid4().hex
    reply = place["client"].post(f"{api}/chats/{chat}/turn", headers={"x-lamb-chat": "1"},
        json={"content": marker, "revision": 0, "request_id": str(uuid.uuid4())})
    assert reply.status_code == 200 and marker in reply.text
    captured = capfd.readouterr()
    assert marker not in captured.out + captured.err + caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["simple-bypass", "full-conversation-bypass", "debug-bypass"])
@pytest.mark.parametrize("stream", [True, False])
async def test_echo_connectors_keep_the_answer_on_the_response_channel(model, stream, capfd, caplog):
    marker = "response-" + uuid.uuid4().hex
    response = await bypass.llm_connect([{"role": "user", "content": marker}], stream=stream, llm=model, body={})
    if stream:
        text = "".join([json.loads(event[6:])["choices"][0]["delta"].get("content", "")
                       async for event in response if "[DONE]" not in event])
    else:
        text = response["choices"][0]["message"]["content"]
    assert marker in text
    captured = capfd.readouterr()
    assert not captured.out and not captured.err
    assert marker not in caplog.text


def test_empty_echo_preserves_the_no_message_fallback():
    assert bypass.format_simple_response([]) == "No messages provided"
