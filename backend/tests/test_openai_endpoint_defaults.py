"""Issue #593: real connector/SDK, synthetic org, no network.

Run with --runxfail to see the unresolved failures before fixing the application.
The strict xfails keep them visible in the ordinary backend suite; an unexpected
pass fails the suite until the corresponding marker is removed with the fix.
Completion checks substitute organization lookup and the provider HTTP transport.
Settings checks separately substitute authorization and provider discovery.
"""

import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from openai import AsyncOpenAI

import config
from lamb.completions.connectors import openai as connector
from lamb.completions.org_config_resolver import OrganizationConfigResolver


DEFAULT_URL = "https://api.openai.com/v1"
CUSTOM_URL = "https://gateway.example.test/openai/v1"
MISSING = object()
MESSAGES = [{"role": "user", "content": "Say endpoint-ok."}]


def organization(monkeypatch, base_url=MISSING, **changes):
    provider = {"api_key": "synthetic-org-key", "models": ["test-model"],
                "default_model": "test-model", **changes}
    if base_url is not MISSING:
        provider["base_url"] = base_url
    org = {"id": 71, "slug": "endpoint-regression", "name": "Endpoint regression",
           "is_system": False, "config": {"setups": {"default": {
               "providers": {"openai": provider,
                             "ollama": {"base_url": "http://ollama.example.test:11434"}},
               "global_default_model": {"provider": "openai", "model": "test-model"}}}}}
    # Keep real resolution methods, without initializing any application database.
    resolver = OrganizationConfigResolver.__new__(OrganizationConfigResolver)
    resolver._org = org
    resolver._config_cache = {}
    resolver.setup_name = "default"
    resolver.assistant_owner = "teacher@example.test"
    monkeypatch.setattr(connector, "OrganizationConfigResolver", lambda _: resolver)
    return org, resolver


@pytest_asyncio.fixture
async def provider_http(monkeypatch):
    requests = []
    clients = []
    monkeypatch.setattr(config, "OPENAI_BASE_URL", DEFAULT_URL)
    monkeypatch.setattr(config, "OLLAMA_BASE_URL", "http://ollama.example.test:11434")
    monkeypatch.setenv("OPENAI_BASE_URL", DEFAULT_URL)
    monkeypatch.setenv("OPENAI_API_KEY", "deployment-key-must-not-be-used")
    monkeypatch.setattr(connector, "_openai_clients", {})

    def respond(request):
        requests.append(request)
        body = json.loads(request.content)
        common = {"id": "chatcmpl-synthetic", "created": 1, "model": body["model"]}
        if body["stream"]:
            chunks = [
                {**common, "object": "chat.completion.chunk", "choices": [
                    {"index": 0, "delta": {"role": "assistant", "content": "endpoint-ok"},
                     "finish_reason": None}]},
                {**common, "object": "chat.completion.chunk", "choices": [
                    {"index": 0, "delta": {}, "finish_reason": "stop"}]},
            ]
            data = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks)
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                  text=data + "data: [DONE]\n\n")
        return httpx.Response(200, json={**common, "object": "chat.completion", "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "endpoint-ok"},
             "finish_reason": "stop"}]})

    def make_client(**kwargs):
        client = AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(respond)))
        clients.append(client)
        return client

    monkeypatch.setattr(connector, "AsyncOpenAI", make_client)
    yield requests
    for client in clients:
        await client.close()


async def assert_completion(resolver, requests, stream, expected_url):
    # Exercise the actual organization model fallback as well as the connector.
    selection = resolver.resolve_model_for_completion("retired-model", "openai", {"openai"})
    assert selection == {"provider": "openai", "model": "test-model"}
    result = await connector.llm_connect(copy.deepcopy(MESSAGES), stream=stream,
                                         llm=selection["model"], assistant_owner=resolver.assistant_owner)
    if stream:
        generator, _ = result
        data = "".join([chunk async for chunk in generator])
        assert data.endswith("data: [DONE]\n\n")
        events = [json.loads(line[6:]) for line in data.splitlines()
                  if line.startswith("data: ") and line != "data: [DONE]"]
        answer = "".join(choice.get("delta", {}).get("content") or ""
                         for event in events for choice in event["choices"])
        assert answer == "endpoint-ok"
    else:
        assert result["choices"][0]["message"]["content"] == "endpoint-ok"
    assert len(requests) == 1
    assert str(requests[0].url) == expected_url + "/chat/completions"
    assert requests[0].headers["authorization"] == "Bearer synthetic-org-key"
    payload = json.loads(requests[0].content)
    assert payload["model"] == "test-model"
    assert payload["messages"] == MESSAGES


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("base_url", [MISSING, "", None], ids=["omitted", "empty", "null"])
@pytest.mark.xfail(strict=True, raises=ValueError,
                   reason="#593: #566 rejects the supported default OpenAI endpoint")
async def test_default_endpoint_completes_with_saved_key(monkeypatch, provider_http, base_url, stream):
    org, resolver = organization(monkeypatch, base_url)
    before = copy.deepcopy(org)
    await assert_completion(resolver, provider_http, stream, DEFAULT_URL)
    assert org == before, "completion must not rewrite saved settings"


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("base_url", [DEFAULT_URL, CUSTOM_URL], ids=["standard", "custom"])
async def test_explicit_endpoint_completes(monkeypatch, provider_http, base_url, stream):
    org, resolver = organization(monkeypatch, base_url)
    before = copy.deepcopy(org)
    await assert_completion(resolver, provider_http, stream, base_url)
    assert org == before


@pytest.mark.asyncio
@pytest.mark.parametrize("changes, message", [
    ({"api_key": ""}, "credentials or endpoint missing"),
    ({"enabled": False}, "not enabled"),
], ids=["cleared-key", "disabled-provider"])
async def test_credentials_and_disables_never_use_deployment_key(
        monkeypatch, provider_http, changes, message):
    organization(monkeypatch, DEFAULT_URL, **changes)
    with pytest.raises(ValueError, match=message):
        await connector.llm_connect(MESSAGES, llm="test-model", assistant_owner="teacher@example.test")
    assert provider_http == []


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_provider", [
    None,
    pytest.param("openai", marks=pytest.mark.xfail(strict=True, raises=HTTPException,
                 reason="#593: API settings dict shadows config.OPENAI_BASE_URL")),
    pytest.param("ollama", marks=pytest.mark.xfail(strict=True, raises=HTTPException,
                 reason="#593: API settings dict shadows config.OLLAMA_BASE_URL")),
], ids=["explicit-urls", "default-openai", "default-ollama"])
async def test_settings_read_accepts_default_urls(monkeypatch, provider_http, missing_provider):
    from creator_interface import api_status_checker, organization_router

    org, _ = organization(monkeypatch, DEFAULT_URL)
    if missing_provider:
        del org["config"]["setups"]["default"]["providers"][missing_provider]["base_url"]
    before = copy.deepcopy(org)
    monkeypatch.setattr(organization_router, "verify_organization_admin_access",
                        AsyncMock(return_value={"organization": org}))
    # Provider discovery is independent; do not make real aiohttp requests here.
    monkeypatch.setattr(api_status_checker, "check_organization_api_status", AsyncMock(return_value={
        "providers": {"openai": {"status": "working", "models": ["test-model"]}}}))
    settings = await organization_router.get_api_settings(SimpleNamespace(), org=None)
    assert settings["openai_base_url"] == DEFAULT_URL
    assert settings["ollama_base_url"] == config.OLLAMA_BASE_URL
    assert settings["openai_api_key_set"] is True
    assert settings["selected_models"]["openai"] == ["test-model"]
    assert org == before
