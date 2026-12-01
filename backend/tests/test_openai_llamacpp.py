"""Opt-in real local-model completion smoke for #593, before the product fix.

LAMB_TEST_LLAMA_URL must name a local llama.cpp server; LAMB_TEST_LLAMA_MODEL is
its model alias. Synthetic credentials only. Ordinary offline runs skip these
cases. --runxfail makes the omitted-endpoint regression fail normally.
"""

import copy
import json
import os
from unittest.mock import Mock
from urllib.parse import urlparse

import httpx
import pytest
import pytest_asyncio
from fastapi.responses import StreamingResponse
from openai import AsyncOpenAI

import config
from lamb.completions import main as runner, org_config_resolver
from lamb.completions.connectors import openai as connector
from lamb.completions.conversation_state import PromptContext
from lamb.lamb_classes import Assistant
from tests.test_openai_endpoint_defaults import MISSING, organization


pytestmark = pytest.mark.skipif(not os.environ.get("LAMB_TEST_LLAMA_URL"),
                                reason="real local llama.cpp smoke is opt-in")


class DefaultEndpointRegression(AssertionError):
    """Only the known #593 failure can be an expected failure."""


@pytest_asyncio.fixture
async def local_model(monkeypatch):
    url = os.environ["LAMB_TEST_LLAMA_URL"].rstrip("/")
    parsed = urlparse(url)
    assert parsed.scheme == "http" and parsed.hostname in {
        "localhost", "127.0.0.1", "::1", "host.docker.internal"
    }, "This smoke test only permits a local HTTP server"
    assert not parsed.username and not parsed.password and not parsed.query and not parsed.fragment
    assert parsed.path == "/v1"
    model = os.environ.get("LAMB_TEST_LLAMA_MODEL", "course-4b")
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        response = await client.get(url + "/models")
        response.raise_for_status()
        assert model in [item["id"] for item in response.json()["data"]]
    monkeypatch.setattr(config, "OPENAI_BASE_URL", url)
    monkeypatch.setenv("OPENAI_BASE_URL", url)
    monkeypatch.setattr(connector, "_openai_clients", {})
    clients, requests = [], []

    async def observe(request):
        # A real network request, observed before transport. No fake response.
        assert str(request.url) == url + "/chat/completions", "unexpected provider destination"
        assert request.headers["authorization"] == "Bearer synthetic-org-key"
        body = json.loads(request.content)
        assert body["model"] == model
        assert body["messages"][0]["role"] == "system"
        assert body["messages"][0]["content"] == "Reply briefly in English."
        requests.append(body)

    def make_client(**kwargs):
        kwargs["max_retries"] = 0
        client = AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(
            trust_env=False, event_hooks={"request": [observe]}))
        clients.append(client)
        return client

    monkeypatch.setattr(connector, "AsyncOpenAI", make_client)
    yield url, model, requests
    for client in clients:
        await client.close()


async def answer(response, stream):
    if isinstance(response, StreamingResponse):
        chunks = [chunk async for chunk in response.body_iterator]
        text = "".join(chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in chunks)
    else:
        text = response.body.decode()
    if response.status_code == 500 and "OpenAI credentials or endpoint missing" in text:
        raise DefaultEndpointRegression("#593: completion rejected the local default URL")
    assert response.status_code == 200, text
    if stream:
        assert text.endswith("data: [DONE]\n\n"), text
        events = [json.loads(line[6:]) for line in text.splitlines()
                  if line.startswith("data: ") and line != "data: [DONE]"]
        assert not any("error" in event for event in events), text
        content = "".join(choice.get("delta", {}).get("content") or ""
                          for event in events for choice in event.get("choices", []))
        context = next(event["prompt_context"] for event in events if "prompt_context" in event)
    else:
        body = json.loads(text)
        assert "error" not in body, body
        content = body["choices"][0]["message"]["content"]
        context = body["prompt_context"]
    assert content and content.strip(), "real model returned no assistant text"
    return content, context


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("implicit", [
    False,
    pytest.param(True, marks=pytest.mark.xfail(strict=True, raises=DefaultEndpointRegression,
                 reason="#593: real completion rejects a deployment-default endpoint")),
], ids=["explicit-url", "default-url"])
async def test_real_local_completion_and_continuation(monkeypatch, local_model, implicit, stream):
    url, model, requests = local_model
    org, resolver = organization(monkeypatch, MISSING if implicit else url,
                                 models=[model], default_model=model)
    org["config"]["setups"]["default"]["global_default_model"]["model"] = model
    before = copy.deepcopy(org)
    monkeypatch.setattr(org_config_resolver, "OrganizationConfigResolver", lambda *a, **k: resolver)
    assistant = Assistant(id=901, organization_id=org["id"], name="Local connector smoke",
        description="Synthetic test only", owner=resolver.assistant_owner,
        api_callback=json.dumps({"connector": "openai", "llm": "retired-model",
                                 "prompt_processor": "simple_augment", "rag_processor": ""}),
        system_prompt="Reply briefly in English.", prompt_template="{user_input}",
        pre_retrieval_endpoint="", post_retrieval_endpoint="", RAG_endpoint="",
        RAG_Top_k=3, RAG_collections="")
    monkeypatch.setattr(runner, "get_assistant_details", lambda _: assistant)
    # Account lookup and usage persistence are outside this connector smoke.
    monkeypatch.setattr(runner.db_manager, "log_token_usage", Mock())
    body = {"messages": [{"role": "user", "content": "What is two plus two?"}],
            "stream": stream, "max_tokens": 32, "temperature": 0}
    response = await runner.run_lamb_assistant(body, assistant.id, return_prompt_context=True)
    first, context = await answer(response, stream)
    body["messages"] += [{"role": "assistant", "content": first},
                         {"role": "user", "content": "Reply with a short acknowledgment."}]
    response = await runner.run_lamb_assistant(body, assistant.id,
        prompt_context=PromptContext.from_payload(context), return_prompt_context=True)
    _, continued = await answer(response, stream)
    assert continued == context
    assert len(requests) == 2
    assert len(requests[1]["messages"]) == 4
    assert requests[1]["messages"][2] == {"role": "assistant", "content": first}
    assert org == before
