"""An image that a model rejects cannot turn into a different, text-only request."""
import asyncio
import json
from contextlib import closing
from types import SimpleNamespace

import httpx
import openai
import pytest
from fastapi import HTTPException

from lamb import access_keys, native_chat
from lamb.completions import main as runner
from lamb.completions.connectors import openai as connector
from tests import test_student_uploads as files
from tests.test_student_uploads import place as uploads
from tests.test_conversations import stored


def rejection(status, reason):
    response = httpx.Response(status, request=httpx.Request("POST", "http://offline.invalid/v1"))
    return openai.APIStatusError("Private request contents", response=response, body=reason)


@pytest.mark.parametrize("status,reason,expected", [
    (400, {"message": "Model only accepts text-only input"}, True),
    (400, {"param": "messages[0].content[1].image_url"}, True),
    (422, {"error": {"code": "invalid_image"}}, True),
    (415, None, True),
    (400, {"message": "Maximum output length exceeded"}, False),
    (401, {"message": "image API token invalid"}, False),
    (429, {"message": "too many images"}, False),
    (500, {"message": "vision service unavailable"}, False),
])
def test_classify_only_image_input_failures(status, reason, expected):
    assert connector._rejected_image(rejection(status, reason)) is expected


def test_native_image_part_must_not_disappear():
    with pytest.raises(HTTPException) as problem:
        connector.transform_multimodal_to_vision_format([
            {"role": "user", "content": [{"type": "image"}, {"type": "text", "text": "Describe it"}]}
        ])
    assert problem.value.detail["code"] == "imageRejected"


@pytest.mark.parametrize("channel", ["student", "creator", "sync"])
def test_image_rejected_without_transport_details_or_false_answer(uploads, monkeypatch, channel):
    stream = channel != "sync"
    models = ["course-text", "other"]
    config = {"enabled": True, "api_key": "test-key", "base_url": "http://offline.invalid/v1",
              "models": models, "default_model": models[1]}
    resolver = SimpleNamespace(organization={"name": "example"}, get_provider_config=lambda _: config,
                               default_model_on=lambda _: models[1])
    monkeypatch.setattr(connector, "OrganizationConfigResolver", lambda owner: resolver)
    monkeypatch.setattr(runner, "resolve_completion_config",
                        lambda _, settings: {**settings, "connector": "openai", "llm": models[0]})
    calls = []

    async def create(**params):
        calls.append((params["model"], connector.has_images_in_messages(params["messages"]), params["stream"]))
        raise rejection(400, {"message": "Image input unsupported. Private upstream data"})

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(connector, "_get_openai_client", lambda *args: client)
    db = uploads["db"]
    if channel == "student":
        api = files.enter(uploads, "vision-check")
        chat = files.new_chat(uploads, api)
        pic = files.attach(uploads, api, chat, "leaf.png", files.PNG).json()["id"]
        response, _ = files.send(uploads, api, chat, "Describe this", [pic])
        assert response.status_code == 200
        assert list(map(json.loads, response.text.splitlines())) == [{"error": "imageRejected"}]
        tree, _, pending, _ = stored(uploads, chat)
        assert pending is None
        assert [m["role"] for m in native_chat.selected_messages(tree)] == ["user"]
    else:
        messages = [{"role": "user", "content": [
            {"type": "text", "text": "Describe this"},
            {"type": "image_url", "image_url": {"url": "https://offline.invalid/leaf.png"}}]}]
        key = access_keys.for_activity(db, uploads["activity"]["id"])
        async def start():
            result = await runner.run_lamb_assistant({"messages": messages, "stream": stream}, uploads["sees"], key=key)
            return [item async for item in result.body_iterator]

        if stream:
            chunks = asyncio.run(start())
            assert len(chunks) == 1 and chunks[0].startswith("data: ")
            event = json.loads(chunks[0][6:])
            assert "choices" not in event
            problem = event["error"]
        else:
            with pytest.raises(HTTPException) as failed:
                asyncio.run(start())
            assert failed.value.status_code == 422
            problem = failed.value.detail
        assert problem["code"] == "imageRejected"
        assert "select a model" in problem["message"] and "Private" not in str(problem)
    assert calls == [(models[0], True, stream)]
    with closing(db.get_connection()) as c:
        outcome, detail = c.execute(f"""SELECT outcome,detail FROM {db.table_prefix}call_log
            WHERE assistant_id=? ORDER BY rowid DESC LIMIT 1""", (uploads["sees"],)).fetchone()
        assert outcome == "refused" and "Private" not in str(detail)
