"""Issue #593: real connector/SDK, synthetic org, no network.

Completion checks substitute organization lookup and the provider HTTP transport.
Settings checks separately substitute authorization and provider discovery.
"""

import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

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
    ({"api_key": ""}, "API key missing"),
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
    "openai", "ollama",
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


@pytest.mark.parametrize("base_url", [MISSING, "", None, "  "], ids=["omitted", "empty", "null", "whitespace"])
def test_deployment_default_is_resolved_without_changing_credentials(monkeypatch, base_url):
    from lamb.completions.provider_config import effective_openai_config
    monkeypatch.setattr(config, "OPENAI_BASE_URL", CUSTOM_URL + "/")
    saved = {"api_key": "", "enabled": False, "models": []}
    if base_url is not MISSING:
        saved["base_url"] = base_url
    before = copy.deepcopy(saved)
    resolved = effective_openai_config(saved)
    assert resolved == {**saved, "base_url": CUSTOM_URL}
    assert saved == before


@pytest.mark.asyncio
@pytest.mark.parametrize("changes", [{"api_key": ""}, {"enabled": False}])
async def test_status_checker_refuses_cleared_key_or_disabled_provider(monkeypatch, changes):
    from creator_interface import api_status_checker
    session = Mock(side_effect=AssertionError("must not contact a provider"))
    monkeypatch.setattr(api_status_checker.aiohttp, "ClientSession", session)
    status = await api_status_checker.APIStatusChecker({})._check_openai(
        {"api_key": "synthetic-org-key", **changes})
    assert status["status"] == "not_configured"
    session.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [MISSING, "", None, "  ", "  " + DEFAULT_URL + "/  "],
                         ids=["omitted-preserves", "empty-resets", "null-resets", "whitespace-resets", "custom-saves"])
async def test_settings_save_read_roundtrip_preserves_key_models_and_disable(monkeypatch, provider_http, value):
    from creator_interface import api_status_checker, organization_router
    org, _ = organization(monkeypatch, CUSTOM_URL, enabled=False)
    before = copy.deepcopy(org["config"])
    monkeypatch.setattr(organization_router, "verify_organization_admin_access",
                        AsyncMock(return_value={"organization": org, "organization_id": org["id"]}))
    save = Mock(return_value=True)
    monkeypatch.setattr(organization_router.db_manager, "update_organization_config", save)
    monkeypatch.setattr(api_status_checker, "check_organization_api_status", AsyncMock(return_value={"providers": {}}))
    fields = {"openai_api_key": ""}  # blank form key means retain the saved secret
    if value is not MISSING:
        fields["openai_base_url"] = value
    await organization_router.update_api_settings(SimpleNamespace(),
        organization_router.OrgAdminApiSettings(**fields))
    expected = copy.deepcopy(before)
    if value is not MISSING:
        expected["setups"]["default"]["providers"]["openai"]["base_url"] = (value or "").strip().rstrip("/")
    save.assert_called_once_with(org["id"], expected)
    result = await organization_router.get_api_settings(SimpleNamespace())
    expected_url = CUSTOM_URL if value is MISSING else DEFAULT_URL
    assert result["openai_base_url"] == expected_url
    assert result["openai_default_base_url"] == DEFAULT_URL
    assert result["openai_base_url_is_default"] is (value is not MISSING and not (value or "").strip())
    assert result["openai_api_key_set"] is True
    assert "openai" not in result["selected_models"]  # disabled providers stay unavailable


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("entrypoint", ["run_lamb_assistant", "create_completion"])
async def test_missing_key_reaches_clients_as_failure(monkeypatch, provider_http, stream, entrypoint):
    from fastapi.responses import StreamingResponse
    from creator_interface import learning_assistant_proxy as proxy
    from lamb.completions import main as runner, org_config_resolver
    from lamb.lamb_classes import Assistant
    org, resolver = organization(monkeypatch, api_key="")
    monkeypatch.setattr(org_config_resolver, "OrganizationConfigResolver", lambda *a, **k: resolver)
    assistant = Assistant(id=901, organization_id=org["id"], name="Error regression",
        description="Synthetic test", owner=resolver.assistant_owner,
        api_callback=json.dumps({"connector": "openai", "llm": "test-model",
                                 "prompt_processor": "simple_augment", "rag_processor": "no_rag"}),
        system_prompt="Reply briefly.", prompt_template="{user_input}",
        pre_retrieval_endpoint="", post_retrieval_endpoint="", RAG_endpoint="",
        RAG_Top_k=3, RAG_collections="")
    monkeypatch.setattr(runner, "get_assistant_details", lambda _: assistant)
    body = {"messages": copy.deepcopy(MESSAGES), "stream": stream}
    if entrypoint == "create_completion" and not stream:
        with pytest.raises(HTTPException) as error:
            await runner.create_completion(body, assistant.id)
        assert error.value.status_code == 500
        assert "API Settings" in error.value.detail
        assert provider_http == []
        return
    response = await getattr(runner, entrypoint)(body, assistant.id)
    service = Mock()
    service.add_user_message_and_create_if_needed.return_value = {"chat_id": "synthetic-chat"}
    monkeypatch.setattr(proxy, "chats_service", service)
    monkeypatch.setattr(proxy, "run_lamb_assistant", AsyncMock(return_value=response))
    auth = SimpleNamespace(user={"id": 71, "email": resolver.assistant_owner},
                           can_access_assistant=Mock(return_value="owner"))
    forwarded = await proxy.proxy_assistant_chat(assistant.id,
        SimpleNamespace(json=AsyncMock(return_value=body)), auth)
    assert forwarded.status_code == 500
    assert forwarded.headers["X-Chat-Id"] == "synthetic-chat"
    if isinstance(forwarded, StreamingResponse):
        data = b"".join([c if isinstance(c, bytes) else c.encode() async for c in forwarded.body_iterator]).decode()
        assert data.endswith("\n\n")
        error = json.loads(data.removeprefix("data: "))["error"]
    else:
        error = json.loads(forwarded.body)["error"]
    assert "API key missing" in error["message"]
    assert "API Settings" in error["message"]
    assert "deployment-key-must-not-be-used" not in error["message"]
    service.add_assistant_response.assert_not_called()
    assert provider_http == []
