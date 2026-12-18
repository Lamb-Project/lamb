"""Dashboard provider contracts. The HTTP double always runs in process."""

import asyncio
import copy
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from creator_interface import api_status_checker as checker


pytestmark = pytest.mark.asyncio
OPENAI = {"base_url": "https://example.test/v1", "api_key": "test-key", "default_model": "one"}
OLLAMA = {"base_url": "https://local.test"}
CATALOG = {"data": [{"id": "one"}, {"id": "two"}]}
TAGS = {"models": [{"name": "local:1"}]}


def config(**providers):
    return {"setups": {"default": {"providers": providers}}}


class Replies:
    def __init__(self):
        self.catalog = (200, CATALOG)
        self.completion = (200, None)
        self.local = (200, TAGS)
        self.calls = []

    @asynccontextmanager
    async def request(self, method, url, *, timeout, headers=None, json=None):
        assert timeout.total == 10
        self.calls.append((method, url, (headers or {}).copy(), json))
        reply = self.local if url.endswith("/api/tags") else self.completion if method == "POST" else self.catalog
        if isinstance(reply, BaseException):
            raise reply
        status, body = reply
        decode = AsyncMock(side_effect=ValueError("not JSON")) if isinstance(body, str) else AsyncMock(return_value=body)
        yield SimpleNamespace(status=status, json=decode, text=AsyncMock(return_value=str(body)))

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)


@pytest.fixture
def web(monkeypatch):
    replies = Replies()

    @asynccontextmanager
    async def session():
        yield replies

    replies.open = Mock(side_effect=session)
    monkeypatch.setattr(checker.aiohttp, "ClientSession", replies.open)
    return replies


async def test_combined_status_and_request_contract(web):
    source = config(openai=OPENAI, ollama=OLLAMA, unrelated={"enabled": True})
    before = copy.deepcopy(source)
    result = await checker.check_organization_api_status(source)
    assert source == before
    assert result == {
        "overall_status": "working",
        "summary": {"configured_count": 2, "working_count": 2, "total_models": 3},
        "providers": {
            "openai": {"provider": "openai", "status": "working", "api_base": OPENAI["base_url"],
                       "models": ["one", "two"], "model_count": 2, "tested_model": "one",
                       "default_model_valid": True, "needs_model_selection": False, "streaming": "enabled"},
            "ollama": {"provider": "ollama", "status": "working", "api_base": OLLAMA["base_url"],
                       "models": ["local:1"], "model_count": 1},
        },
    }
    auth = {"Authorization": "Bearer test-key", "Content-Type": "application/json"}
    assert sorted(web.calls) == [
        ("GET", "https://example.test/v1/models", auth, None),
        ("GET", "https://local.test/api/tags", {}, None),
        ("POST", "https://example.test/v1/chat/completions", {**auth, "Accept": "text/event-stream"},
         {"model": "one", "stream": True, "messages": [{"role": "user", "content": "Hi"}]}),
    ]


async def test_neither_provider_configured(web):
    result = await checker.APIStatusChecker({}).check_all_apis()
    assert result == {"overall_status": "not_configured", "providers": {},
                      "summary": {"configured_count": 0, "working_count": 0, "total_models": 0}}
    web.open.assert_not_called()


@pytest.mark.parametrize("name, settings", [
    ("openai", {**OPENAI, "api_key": ""}), ("openai", {**OPENAI, "enabled": False}),
    ("ollama", {}), ("ollama", {**OLLAMA, "enabled": False}),
])
async def test_no_session_for_missing_or_disabled_provider(web, name, settings):
    result = await checker.check_organization_api_status(config(**{name: settings}))
    web.open.assert_not_called()
    provider = result["providers"][name]
    assert provider["status"] == "not_configured" and provider["models"] == []
    assert result["overall_status"] == "error"
    assert result["summary"] == {"configured_count": 1, "working_count": 0, "total_models": 0}


@pytest.mark.parametrize("reply, code", [
    ((401, "no"), "invalid_api_key"), ((403, "no"), "forbidden"), ((503, "later"), "models_fetch_failed"),
    (asyncio.TimeoutError(), "timeout"), (checker.aiohttp.ClientError("offline"), "connection_error"),
    ((200, {"data": [{}]}), "connection_error"),
])
async def test_failed_catalog_is_isolated_and_never_completes(web, reply, code):
    web.catalog = reply
    result = await checker.check_organization_api_status(config(openai=OPENAI, ollama=OLLAMA))
    assert result["overall_status"] == "partial"
    assert result["summary"] == {"configured_count": 2, "working_count": 1, "total_models": 1}
    status = result["providers"]["openai"]
    assert status["status"] == "error" and status["error_code"] == code
    assert status["models"] == [] and status["default_model_valid"] is False
    assert status["needs_model_selection"] is False
    assert [call[0] for call in web.calls] == ["GET", "GET"]


@pytest.mark.parametrize("catalog, default", [(CATALOG, ""), (CATALOG, "retired"), ({"data": []}, None)])
async def test_selection_replaces_a_completion_when_needed(web, catalog, default):
    web.catalog = 200, catalog
    status = await checker.APIStatusChecker({})._check_openai({**OPENAI, "default_model": default})
    assert status["status"] == "working" and status["warning"]
    assert status["default_model_valid"] is False and status["needs_model_selection"] is True
    assert status["model_count"] == len(catalog["data"])
    if default:
        assert status["configured_default_model"] == default
    assert len(web.calls) == 1


@pytest.mark.parametrize("reply, state, code", [
    ((400, {"error": {"code": "unsupported_value", "message": "Stream unavailable"}}), "working", None),
    ((429, "busy"), "working", None), (asyncio.TimeoutError(), "working", None),
    ((402, "pay"), "error", "payment_required"), ((500, "down"), "error", "test_failed"),
    ((400, {"error": {"code": "rejected", "message": "invalid"}}), "error", "rejected"),
])
async def test_completion_outcomes_keep_the_catalog(web, reply, state, code):
    web.completion = reply
    status = await checker.APIStatusChecker({})._check_openai(OPENAI)
    assert status["status"] == state and status.get("error_code") == code
    assert status["models"] == ["one", "two"] and status["model_count"] == 2
    assert status["default_model_valid"] is True and status["needs_model_selection"] is False
    assert status["warning" if state == "working" else "error"]
    if isinstance(reply, tuple) and reply[0] == 400 and state == "working":
        assert status["streaming"] == "disabled"
    assert len(web.calls) == 2


@pytest.mark.parametrize("reply, valid", [((200, None), True), ((404, "missing"), False),
                                          (asyncio.TimeoutError(), False)])
async def test_default_is_tried_if_catalog_is_empty(web, reply, valid):
    web.catalog, web.completion = (200, {"data": []}), reply
    status = await checker.APIStatusChecker({})._check_openai(OPENAI)
    assert status["default_model_valid"] is valid
    assert status["needs_model_selection"] is not valid
    assert status["models"] == [] and len(web.calls) == 2


@pytest.mark.parametrize("reply, message", [
    ((503, "down"), "HTTP 503"), (asyncio.TimeoutError(), "timeout"),
    (checker.aiohttp.ClientError("offline"), "offline"),
])
async def test_ollama_failure(web, reply, message):
    web.local = reply
    status = await checker.APIStatusChecker({})._check_ollama(OLLAMA)
    assert status["status"] == "error" and message in status["error"]
    assert status["models"] == [] and len(web.calls) == 1


async def test_cancelled_check_is_not_a_healthy_provider(web):
    web.local = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await checker.APIStatusChecker({})._check_ollama(OLLAMA)


async def test_propagate_cancellation_from_concurrent_checks(web):
    web.local = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await checker.check_organization_api_status(config(ollama=OLLAMA, openai=OPENAI))


async def test_unexpected_error_does_not_hide_the_working_provider(web, monkeypatch):
    broken = AsyncMock(side_effect=RuntimeError("test"))
    monkeypatch.setattr(checker.APIStatusChecker, "_check_openai", broken)
    result = await checker.check_organization_api_status(config(ollama=OLLAMA, openai=OPENAI))
    broken.assert_awaited_once()
    assert result["overall_status"] == "partial"
    assert result["summary"] == {"configured_count": 2, "working_count": 1, "total_models": 1}
    assert list(result["providers"]) == ["ollama"]
