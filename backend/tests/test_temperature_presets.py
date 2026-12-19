"""Exercise temperature at the outbound connector boundary, with no external model."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException

from creator_interface.assistant_router import prepare_assistant_body
from lamb.completions import main as runner
from tests.test_conversations import place as classroom
from lamb.completions.connectors import openai, ollama
from lamb.completions.generation_options import accepts_temperature, resolve_temperature


@pytest.mark.parametrize("model", ["o1", "o3-mini", "o4-mini", "gpt-5.3", "gpt-6",
                                   "ft:gpt-5-2026:school:custom", "openai/gpt-5.1", "o3:latest"])
def test_reasoning_models_do_not_take_sampling(model):
    assert not accepts_temperature(model)
    for preset in ("lowest", "standard", "high"):
        for value in (None, 0, 0.3):
            assert resolve_temperature(model, preset, value) is None


@pytest.mark.parametrize("model", ["gpt-4o", "llama3.2:3b", "o10", "gpt-50"])
def test_presets(model):
    assert accepts_temperature(model)
    for client in (None, 0, 0.8):
        assert resolve_temperature(model, "lowest", client) == 0
        assert resolve_temperature(model, "standard", client) == client
        assert resolve_temperature(model, "high", client) == 1.2


@pytest.mark.parametrize("invalid", [0, 1.2, None, False, [], {}, "High", ""])
def test_creator_rejects_non_preset(invalid):
    with pytest.raises(HTTPException) as exc:
        prepare_assistant_body({"name": "Example", "metadata": json.dumps({"temperature": invalid})},
                               {"id": 8, "email": "t@example.test"})
    assert exc.value.status_code == 422


@pytest.mark.parametrize("preset", [None, "standard", "high", "lowest"])
def test_creator_round_trip(preset):
    metadata = {} if preset is None else {"temperature": preset}
    data, error = prepare_assistant_body({"name": "Example", "metadata": json.dumps(metadata)},
                                         {"id": 8, "email": "t@example.test"})
    assert error is None
    assert json.loads(data["api_callback"]).get("temperature", "standard") == (preset or "standard")


@pytest.mark.asyncio
async def test_command_round_trip():
    from tests.test_aac_authoring import Authoring
    shell, http = Authoring().shell()
    result = await shell.execute("lamb assistant create Sampling --temperature lowest")
    assert result.success, result.error
    body = http.post.call_args.kwargs["json"]
    assert json.loads(body["metadata"])["temperature"] == "lowest"
    http.get.return_value = body
    result = await shell.execute("lamb assistant update 42 --temperature high")
    assert result.success, result.error
    assert json.loads(http.put.call_args.kwargs["json"]["metadata"])["temperature"] == "high"


@pytest.mark.asyncio
async def test_model_capability_preserves_existing_fields(monkeypatch):
    from lamb.completions.connectors import banana_img
    monkeypatch.setattr(runner, "load_plugins", lambda name: {x: None for x in
                        ["openai", "ollama", "banana_img", "bypass"]} if name == "connectors" else {})
    monkeypatch.setattr(openai, "get_available_llms", lambda **kw: ["gpt-4o", "o3"])
    monkeypatch.setattr(ollama, "get_available_llms", AsyncMock(return_value=["llama:3b"]))
    monkeypatch.setattr(banana_img, "get_available_llms", lambda **kw: ["img"])
    monkeypatch.setattr(banana_img, "get_available_llms_with_metadata",
                        lambda **kw: [{"id": "img", "forced_capabilities": {"image_generation": True}}])
    data = (await runner.list_processors_and_connectors(auth=None))["connectors"]
    assert data["openai"]["available_llms"] == ["gpt-4o", "o3"]
    assert data["openai"]["models"] == [{"id": "gpt-4o", "accepts_temperature": True},
                                        {"id": "o3", "accepts_temperature": False}]
    assert data["ollama"]["models"][0]["accepts_temperature"]
    assert not data["bypass"]["models"][0]["accepts_temperature"]
    assert not data["banana_img"]["models"][0]["accepts_temperature"]
    assert data["banana_img"]["models"][0]["forced_capabilities"]["image_generation"]


def provider(monkeypatch, connector, model, fallback):
    config = {"enabled": True, "api_key": "inert-for-double", "base_url": "http://offline.invalid/v1",
              "models": [model, fallback], "default_model": fallback}
    resolver = SimpleNamespace(organization={"name": "example"}, get_provider_config=lambda _: config)
    monkeypatch.setattr(connector, "OrganizationConfigResolver", lambda owner: resolver)


@pytest.mark.asyncio
@pytest.mark.parametrize("model,preset,client,expected", [
    ("gpt-4o", "lowest", 0.7, 0), ("gpt-4o", "high", 0, 1.2), ("gpt-4o", "standard", 0.7, 0.7),
    ("gpt-4o", "standard", None, None), ("gpt-5.1", "high", 0.7, None), ("o3", "lowest", 0, None)])
@pytest.mark.parametrize("stream", [True, False])
async def test_openai_outbound_and_retry(monkeypatch, model, preset, client, expected, stream):
    other = "gpt-5" if model == "gpt-4o" else "gpt-4o"
    provider(monkeypatch, openai, model, other)
    seen = []

    async def create(**params):
        seen.append(params)
        if len(seen) == 1:
            raise openai.APIConnectionError(request=httpx.Request("POST", "http://offline.invalid/v1"))
        if stream:
            async def chunks():
                yield SimpleNamespace(usage=None, model_dump_json=lambda: json.dumps({
                    "choices": [{"delta": {"content": "Answer"}, "finish_reason": "stop"}]}))
            return chunks()
        return SimpleNamespace(model_dump=lambda: {"choices": [{"message": {"content": "Answer"}}]})

    sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(openai, "_get_openai_client", lambda *args: sdk)
    body = {} if client is None else {"temperature": client}
    original = dict(body)
    result = await openai.llm_connect([{"role": "user", "content": "Example"}], stream, body, model,
                                      "teacher@example.test", temperature_preset=preset)
    if stream:
        assert [chunk async for chunk in result[0]]
    assert body == original
    assert [row["model"] for row in seen] == [model, other]
    for row, wanted in zip(seen, (expected, resolve_temperature(other, preset, client))):
        assert row.get("temperature") == wanted
        assert ("temperature" in row) == (wanted is not None)
        assert "temperature_preset" not in row


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("model,preset,expected", [("llama", "lowest", 0), ("llama", "standard", 0.2),
                                                 ("llama", "high", 1.2), ("o3", "high", None)])
async def test_ollama_outbound(monkeypatch, model, preset, expected, stream):
    provider(monkeypatch, ollama, model, model)
    seen = []

    class Reply:
        def post(self, url, json, *, timeout=None):
            assert url.endswith("/api/chat")
            seen.append(json)
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        def raise_for_status(self):
            pass

        async def json(self):
            return {"message": {"content": "Answer"}, "done": True}

        @property
        def content(self):
            async def chunks():
                yield json.dumps(await self.json()).encode()
            return chunks()

    monkeypatch.setattr(ollama, "_get_ollama_session", lambda *args: Reply())
    body = {"temperature": 0.2, "top_p": 0.8, "top_k": 12}
    result = await ollama.llm_connect([{"role": "user", "content": "Example"}], stream, body, model,
                                      "teacher@example.test", temperature_preset=preset)
    if stream:
        chunks, usage = result
        assert [chunk async for chunk in chunks]
        assert not usage
    assert len(seen) == 1
    assert not set(body).intersection(seen[0])
    options = {"top_p": 0.8, "top_k": 12, "num_ctx": 4096}
    if expected is not None:
        options["temperature"] = expected
    assert seen[0]["options"] == options


@pytest.mark.asyncio
async def test_saved_choice_reaches_the_connector_after_model_resolution(classroom, monkeypatch):
    from lamb import access_keys
    db = classroom["db"]
    assistant = db.get_assistant_by_id(classroom["echo"])
    metadata = json.loads(assistant.api_callback)
    metadata.update(connector="openai", llm="gpt-4o", temperature="lowest")
    assistant.api_callback = json.dumps(metadata)
    assert db.update_assistant(assistant.id, assistant)
    # Exercise the stored setting on the effective provider after a configured fallback.
    monkeypatch.setattr(runner, "resolve_completion_config",
                        lambda _, settings: {**settings, "connector": "ollama", "llm": "fixture"})
    load = runner.load_and_validate_plugins
    seen = []

    async def receive(**params):
        seen.append(params)
        return {"choices": [{"message": {"content": "Answer", "role": "assistant"}}]}

    def plugins(config):
        processors, connectors, retrieval = load(config)
        return processors, {**connectors, "ollama": receive}, retrieval

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)
    key = access_keys.for_activity(db, classroom["activity"]["id"])
    await runner.run_lamb_assistant({"messages": [{"role": "user", "content": "Example"}],
                                     "stream": False, "temperature": 0.6}, assistant.id, key=key)
    assert seen[0]["llm"] == "fixture"
    assert seen[0]["temperature_preset"] == "lowest"
    assert seen[0]["body"]["temperature"] == 0.6
