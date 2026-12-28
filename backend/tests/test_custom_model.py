"""The model a teacher names answers, and the organization's default model answers when it is gone (#840)."""
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import aiohttp
import httpx
import pytest
from openai import NotFoundError
from lamb.completions.connectors import ollama, openai
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.completions.provider_error import ProviderFailure

ASK = [{"role": "user", "content": "Example"}]
PICTURE = [{"role": "user", "content": [{"type": "text", "text": "Describe it"},
                                        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]}]


def settings(provider, default, own="own", models=("chosen", "own", "general")):
    resolver = OrganizationConfigResolver("teacher@example.test")
    resolver._org = {"name": "example", "config": {"setups": {"default": {
        "global_default_model": default, "providers": {provider: {
            "enabled": True, "api_key": "inert", "base_url": "http://offline.invalid", "models": list(models),
            "default_model": own}}}}}}
    return resolver


@pytest.mark.parametrize("default,expected", [
    ({"provider": "openai", "model": "general"}, "general"),
    ({"provider": "openai", "model": "disabled"}, "own"),
    ({"provider": "ollama", "model": "general"}, "own")])
def test_the_default_model_of_the_organization_comes_first(default, expected):
    assert settings("openai", default).default_model_on("openai") == expected
    assert settings("openai", default).default_model_on("ollama") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("messages", [ASK, PICTURE])
async def test_openai_without_the_chosen_model(monkeypatch, stream, messages):
    resolver = settings("openai", {"provider": "openai", "model": "general"})
    monkeypatch.setattr(openai, "OrganizationConfigResolver", lambda owner: resolver)
    asked = []

    async def create(**params):
        asked.append(params["model"])
        assert openai.has_images_in_messages(params["messages"]) is (messages is PICTURE)
        if params["model"] == "chosen":
            reply = httpx.Response(404, request=httpx.Request("POST", "http://offline.invalid"))
            raise NotFoundError("gone", response=reply, body={"code": "model_not_found"})
        if not stream:
            return SimpleNamespace(model_dump=lambda: {"choices": []})

        async def chunks():
            yield SimpleNamespace(usage=None, model_dump_json=lambda: json.dumps(
                {"choices": [{"delta": {"content": "Answer"}, "finish_reason": "stop"}]}))
        return chunks()

    monkeypatch.setattr(openai, "_get_openai_client", lambda *args: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    result = await openai.llm_connect(messages, stream, {}, "chosen", "teacher@example.test")
    if stream:
        chunks, result = result
        assert "Answer" in "".join([chunk async for chunk in chunks])
    assert asked == ["chosen", "general"]
    assert result.served_model == "general"


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("status,default,expected", [
    (404, {"provider": "ollama", "model": "general"}, ["chosen", "general"]),
    (404, {"provider": "ollama", "model": "chosen"}, ["chosen"]),
    (500, {"provider": "ollama", "model": "general"}, ["chosen"])])
async def test_ollama_without_the_chosen_model(monkeypatch, stream, status, default, expected):
    resolver = settings("ollama", default)
    monkeypatch.setattr(ollama, "OrganizationConfigResolver", lambda owner: resolver)
    asked = []

    class Reply:
        def __init__(self, model):
            self.model = model

        def raise_for_status(self):
            if self.model == "chosen":
                raise aiohttp.ClientResponseError(None, (), status=status)

        async def json(self):
            return {"message": {"content": "Answer"}, "done": True}

        @property
        def content(self):
            async def lines():
                yield json.dumps(await self.json()).encode()
            return lines()

    @asynccontextmanager
    async def post(url, json, **_):
        asked.append(json["model"])
        yield Reply(json["model"])

    monkeypatch.setattr(ollama, "_get_ollama_session", lambda base: SimpleNamespace(post=post))

    async def answer():
        result = await ollama.llm_connect(ASK, stream, {}, "chosen", "teacher@example.test")
        if not stream:
            return json.dumps(result), result
        return "".join([chunk async for chunk in result[0]]), result[1]

    if expected[-1] == "chosen":
        with pytest.raises(ProviderFailure):
            await answer()
    else:
        text, result = await answer()
        assert "Answer" in text and '"model": "general"' in text and "chosen" not in text
        assert result.served_model == "general"
    assert asked == expected
