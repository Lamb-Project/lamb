"""Exercise the SOFIA grading path to the outgoing SDK call, without an external model."""
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from lamb.completions.connectors import openai
from tests.test_admin_keys import place


@pytest.fixture
def grading(place, monkeypatch):
    db = place["db"]
    teacher, headers = place["people"]["member"]
    org = teacher["organization_id"]
    provider = {"enabled": True, "models": ["gpt-4o", "o3"], "default_model": "gpt-4o",
                "api_key": "test-provider", "base_url": "http://127.0.0.1:9/v1"}
    db.update_organization_config(org, {
        "features": {"api_access": True},
        "setups": {"default": {"providers": {"openai": provider}}},
        "global_default_model": {"provider": "openai", "model": "gpt-4o"},
    })

    delivered = []

    async def create(**params):
        delivered.append(params)
        if params["stream"]:
            async def chunks():
                yield SimpleNamespace(usage=None, model_dump_json=lambda: json.dumps({
                    "choices": [{"delta": {"content": "Grade 8"}, "finish_reason": "stop"}]}))
            return chunks()
        return SimpleNamespace(model_dump=lambda: {
            "id": "test", "model": params["model"], "object": "chat.completion", "created": 1,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "Grade 8"},
                         "finish_reason": "stop"}],
        })

    sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(openai, "_get_openai_client", lambda *args, **kwargs: sdk)
    # The same teacher is reused across cases. Retire the fixture after each
    # run so a later test does not consume another publication slot.
    published = []
    yield place["client"], db, published, headers, delivered
    for aid in published:
        hidden = place["client"].put(f"/creator/assistant/publish/{aid}", headers=headers,
                                     json={"publish_status": False})
        assert hidden.status_code == 200


def author(grading, model, preset):
    client, db, published, headers, _ = grading
    config = {"prompt_processor": "simple_augment", "rag_processor": "no_rag",
              "connector": "openai", "llm": model}
    if preset is not None:
        config["temperature"] = preset
    name = "Grading " + uuid4().hex[:8]
    reply = client.post("/creator/assistant/create_assistant", headers=headers, json={
        "name": name, "description": "Review a short program", "metadata": json.dumps(config),
        "system_prompt": "Grade the submitted program.", "prompt_template": "Submission {user_input}"})
    assert reply.status_code == 201, reply.text[:200]
    aid = reply.json()["assistant_id"]
    stored = db.get_assistant_by_id(aid)
    assert json.loads(stored.api_callback).get("temperature", "standard") == (preset or "standard")
    publication = client.put(f"/creator/assistant/publish/{aid}", headers=headers, json={"publish_status": True})
    assert publication.status_code == 200, publication.text[:200]
    published.append(aid)
    issued = client.post("/creator/api-keys", headers=headers,
                         json={"label": "grading", "assistant_ids": [aid], "expires_in_days": 1})
    assert issued.status_code == 201
    assert issued.json()["assistant_ids"] == [aid]
    return aid, {"Authorization": "Bearer " + issued.json()["api_key"]}


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("model, preset, expected", [
    ("gpt-4o", "lowest", 0), ("gpt-4o", "standard", None), ("gpt-4o", None, None),
    ("gpt-4o", "high", 1.2), ("o3", "lowest", None), ("o3", "high", None),
])
def test_saved_sampling_policy_at_provider_boundary(grading, model, preset, expected, stream):
    client, _, _, _, delivered = grading
    aid, headers = author(grading, model, preset)
    response = client.post("/v1/chat/completions", headers=headers, json={
        "model": f"lamb_assistant.{aid}", "stream": stream,
        "messages": [{"role": "user", "content": "print(2 + 2)"}],
    })
    assert response.status_code == 200, response.text[:200]
    assert "Grade 8" in response.text
    assert len(delivered) == 1
    request = delivered[0]
    assert request["model"] == model
    assert "print(2 + 2)" in request["messages"][-1]["content"]
    assert request.get("temperature") == expected
    assert ("temperature" in request) == (expected is not None)
    assert {"temperature_preset", "seed", "top_p", "unrelated_option"}.isdisjoint(request)


def test_real_sdk_reports_field_and_preserves_chat_and_stream(grading):
    from openai import BadRequestError, OpenAI
    from fastapi.testclient import TestClient

    client, _, _, _, delivered = grading
    aid, headers = author(grading, "gpt-4o", "lowest")
    args = {"model": f"lamb_assistant.{aid}", "messages": [{"role": "user", "content": "Grade the program"}]}
    with OpenAI(api_key=headers["Authorization"].split()[-1], base_url="http://testserver/v1",
                http_client=TestClient(client.app), max_retries=0) as sdk:
        with pytest.raises(BadRequestError) as problem:
            sdk.chat.completions.create(**args, tools=[])
        assert problem.value.param == "tools" and problem.value.type == "invalid_request_error"
        assert not delivered
        one = sdk.chat.completions.create(**args)
        assert one.choices[0].message.content == "Grade 8"
        assert one._request_id.startswith("req_")
        with sdk.chat.completions.create(**args, stream=True) as events:
            assert events.response.headers["x-request-id"] != one._request_id
            assert not any(key.startswith(("openai-", "x-ratelimit-")) for key in events.response.headers)
            assert "".join(event.choices[0].delta.content or "" for event in events) == "Grade 8"
    assert len(delivered) == 2 and all(row["temperature"] == 0 for row in delivered)


def test_sampling_override_is_a_named_client_error_and_never_reaches_the_provider(grading):
    client, _, _, _, delivered = grading
    aid, headers = author(grading, "gpt-4o", "lowest")
    for route in ("/v1/chat/completions", "/chat/completions"):
        for field, value in (("temperature", 0.87), ("seed", 444), ("top_p", 0.72), ("tools", [])):
            response = client.post(route, headers=headers, json={
                "model": f"lamb_assistant.{aid}", "messages": [{"role": "user", "content": "grade"}],
                field: value,
            })
            assert response.status_code == 400
            assert response.json()["error"]["param"] == field
    assert delivered == []


def test_existing_grader_changes_without_rotating_key_or_replacing_prompt(grading):
    client, db, _, teacher_headers, delivered = grading
    aid, api_headers = author(grading, "gpt-4o", None)
    path = f"/creator/assistant/update_assistant/{aid}"
    before = db.get_assistant_by_id(aid)
    request = {
        "model": f"lamb_assistant.{aid}", "stream": False,
        "messages": [{"role": "user", "content": "print(2 + 2)"}],
    }
    for preset, expected in (("lowest", 0), ("standard", None), ("lowest", 0)):
        result = client.put(path, headers=teacher_headers,
                            json={"metadata": json.dumps({"temperature": preset})})
        assert result.status_code == 200, result.text[:200]
        current = db.get_assistant_by_id(aid)
        assert current.system_prompt == before.system_prompt
        assert current.prompt_template == before.prompt_template
        config = json.loads(current.api_callback)
        assert config["temperature"] == preset
        assert (config["llm"], config["connector"]) == ("gpt-4o", "openai")
        response = client.post("/v1/chat/completions", headers=api_headers, json=request)
        assert response.status_code == 200, response.text[:200]
        assert delivered[-1].get("temperature") == expected
        assert ("temperature" in delivered[-1]) == (expected is not None)
    invalid = client.put(path, headers=teacher_headers,
                         json={"metadata": json.dumps({"temperature": 0.1})})
    assert invalid.status_code == 422
    assert json.loads(db.get_assistant_by_id(aid).api_callback)["temperature"] == "lowest"
    assert len(delivered) == 3

def test_publication_is_still_required_for_the_teacher_key(grading):
    client, _, published, teacher_headers, delivered = grading
    aid, api_headers = author(grading, "gpt-4o", "lowest")
    hidden = client.put(f"/creator/assistant/publish/{aid}", headers=teacher_headers,
                        json={"publish_status": False})
    assert hidden.status_code == 200
    published.remove(aid)
    reply = client.post("/v1/chat/completions", headers=api_headers, json={
        "model": f"lamb_assistant.{aid}", "stream": False,
        "messages": [{"role": "user", "content": "print(2 + 2)"}],
    })
    assert reply.status_code == 403
    assert not delivered
