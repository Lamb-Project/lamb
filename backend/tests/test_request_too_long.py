"""A request that does not fit in the model says so, and the question returns to its writer (#663)."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from lamb import access_keys, native_chat
from lamb.completions import main as runner
from lamb.completions.connectors import openai as connector
from tests import test_student_uploads as files
from tests.test_conversations import stored
from tests.test_student_uploads import place as uploads
from tests.test_vision_rejection import rejection

FULL = rejection(400, {"code": "context_length_exceeded", "message": "Maximum context length. Private text"})


@pytest.fixture
def model(uploads, monkeypatch):
    """Two models of the organization. ``answers`` maps the name of each to its error."""
    answers, calls = {"small": FULL, "other": FULL}, []
    config = {"enabled": True, "api_key": "test-key", "base_url": "http://offline.invalid/v1",
              "models": list(answers), "default_model": "other"}
    monkeypatch.setattr(connector, "OrganizationConfigResolver", lambda owner: SimpleNamespace(
        organization={"name": "example"}, get_provider_config=lambda _: config,
        default_model_on=lambda _: config["default_model"]))
    monkeypatch.setattr(runner, "resolve_completion_config",
                        lambda _, settings: {**settings, "connector": "openai", "llm": "small"})

    async def create(**params):
        calls.append(params["model"])
        raise answers[params["model"]]

    monkeypatch.setattr(connector, "_get_openai_client", lambda *args: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    return SimpleNamespace(answers=answers, calls=calls)


def test_the_student_keeps_the_question(uploads, model):
    api = files.enter(uploads, "too-long")
    chat = files.new_chat(uploads, api)
    response, _ = files.send(uploads, api, chat, "A long question", [])
    assert list(map(json.loads, response.text.splitlines())) == [{"error": "requestTooLong"}]
    tree, _, pending, _ = stored(uploads, chat)
    assert pending is None and native_chat.selected_messages(tree) == []
    assert model.calls == ["small", "other"]


@pytest.mark.parametrize("stream", [True, False])
def test_the_teacher_and_the_api_are_told(uploads, model, stream):
    key = access_keys.for_activity(uploads["db"], uploads["activity"]["id"])

    async def ask():
        answer = await runner.run_lamb_assistant(
            {"messages": [{"role": "user", "content": "Long"}], "stream": stream}, uploads["sees"], key=key)
        return [part async for part in answer.body_iterator]

    if stream:
        problem = json.loads(asyncio.run(ask())[0][6:])["error"]
    else:
        with pytest.raises(HTTPException) as failed:
            asyncio.run(ask())
        assert failed.value.status_code == 422
        problem = failed.value.detail
    assert problem["code"] == "requestTooLong" and "Private" not in str(problem)


def test_another_failure_of_the_second_model_is_not_a_length(uploads, model):
    model.answers["other"] = rejection(500, {"message": "down"})
    api = files.enter(uploads, "down")
    response, _ = files.send(uploads, api, files.new_chat(uploads, api), "A question", [])
    assert list(map(json.loads, response.text.splitlines())) == [{"error": "interrupted"}]
