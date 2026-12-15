"""Configured context limits, measurements and stop-before-send behavior."""
import copy
import json
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
from fastapi import HTTPException
from openai import BadRequestError

from creator_interface import organization_router as settings
from lamb.aac import context_budget as budget
from lamb.aac.context_metrics import ContextSizeError
from lamb.aac.driver import public_driver, resolve_driver
from tests.test_aac_legacy import agent, message, tool, turn, FakeStream
from lamb.aac.liteshell.shell import ShellResult


@pytest.fixture
def anyio_backend():
    return "asyncio"


def limits(provider="ollama", model="fixture", url="http://fixture", window=32768, **updates):
    return {"provider": provider, "model": model, "endpoint_id": budget.endpoint_id(provider, url),
            "window": window, "operating_limit": window, "output_reserve": 3072,
            "reasoning_reserve": 1024, **updates}


def prepared(source, *, window=32768, provider="ollama", **changes):
    log = Mock()
    a, p, fake = agent(source, skill_state={"ui_language": "en"}, session_logger=log)
    p.base_url = "http://fixture/v1" if provider == "ollama" else "https://api.openai.com/v1"
    p._lamb_context_budget = limits(provider, a.model, p.base_url, window, **changes)
    return a, p, fake, log


def observations(log, event):
    return [c.args[1] for c in log.log.call_args_list if c.args[0] == event]


@pytest.mark.parametrize("window", [32768, 65536, 131072, 262144, 1048576])
def test_real_window_allows_larger_configurations(window):
    row = limits(window=window)
    assert budget.validate(row, "ollama", "fixture", "http://fixture/v1") == row


@pytest.mark.parametrize("changes", [
    {"window": 32767}, {"window": 0}, {"operating_limit": 32769}, {"operating_limit": 0},
    {"output_reserve": 0}, {"reasoning_reserve": -1}, {"output_reserve": True},
    {"window": "65536"}, {"output_reserve": 2.5}, {"operating_limit": 4096},
    {"provider": "openai"}, {"model": "renamed"}, {"endpoint_id": "unrelated"},
    {"provider_url": "private"}, {"output_reserve": 2**56},
])
def test_invalid_or_mismatched_budget_is_rejected(changes):
    with pytest.raises(ValueError):
        budget.validate({**limits(), **changes}, "ollama", "fixture", "http://fixture")


@pytest.mark.anyio
async def test_real_org_editor_roundtrips_limits_without_disclosing_urls_or_disabling_older_clients():
    from tests.test_aac_org_policy import OrganizationPolicy
    auth, db, request = OrganizationPolicy().fixture(True)
    with patch.object(settings, "_build_auth_context", return_value=auth), patch.object(settings, "db_manager", db):
        data = await settings.get_agent_settings(request)
        assert data["context_endpoints"]["ollama"] == limits()["endpoint_id"]
        assert "http://fixture" not in json.dumps(data)
        for changes in ({"window": 16000}, {"endpoint_id": "old"}, {"output_reserve": 0}):
            with pytest.raises(HTTPException) as problem:
                await settings.update_agent_settings(request, {"context_budget": {**limits(), **changes}})
            assert problem.value.status_code == 400
        db.update_organization_config.assert_not_called()
        answer = await settings.update_agent_settings(request, {"context_budget": limits()})
        assert answer["settings"]["context_budget"] == limits()
        auth.organization["config"] = db.update_organization_config.call_args.args[1]
        assert (await settings.get_agent_settings(request))["settings"]["context_budget"] == limits()
        saved = await settings.update_agent_settings(request, {"language_fallbacks": {"eu":"es"}})
        assert saved["settings"]["context_budget"] == limits()
        cfg = auth.organization["config"]["setups"]["default"]
        cfg["providers"]["ollama"]["base_url"] = "http://other"
        warnings = (await settings.get_agent_settings(request))["warnings"]
        assert any("changed" in text for text in warnings)
        with pytest.raises(HTTPException):
            await settings.update_agent_settings(request, {})
        cleared = await settings.update_agent_settings(request, {"context_budget": None})
        assert "context_budget" not in cleared["settings"]


def test_binding_checks_resolved_model_and_endpoint_without_sending_private_configuration():
    active = limits()
    setup = {"aac": {"context_budget": active}}
    target = {"provider": "ollama", "model": "fixture"}
    provider = {"base_url": "http://fixture", "enabled": True, "api_key": "one"}
    resolver = N(organization={"config":{"setups":{"default":setup}}},
                 get_global_default_model_config=lambda: target,
                 get_provider_config=lambda _: provider)
    assert public_driver(resolve_driver(resolver)) == target
    provider["api_key"] = "rotated"
    assert resolve_driver(resolver)["context_budget"] == active
    for new_url in ("http://other", "http://fixture/proxy"):
        provider["base_url"] = new_url
        with pytest.raises(HTTPException) as error:
            resolve_driver(resolver)
        assert error.value.status_code == 503
        assert new_url not in str(error.value.detail)
    provider["base_url"] = "http://fixture"
    target["model"] = "replacement"
    with pytest.raises(HTTPException):
        resolve_driver(resolver)
    setup["aac"] = {}
    assert "context_budget" not in resolve_driver(resolver)


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("provider", ["ollama", "openai"])
@pytest.mark.parametrize("window", [32768, 65536, 262144])
async def test_window_guard_runs_before_the_provider_and_keeps_history(streaming, provider, window):
    a, p, fake, log = prepared([message("first")], provider=provider, window=window)
    assert await turn(a, streaming) == "first"
    assert len(p.calls) == 1
    request = p.calls[0]
    assert request["max_tokens" if provider == "ollama" else "max_completion_tokens"] == 4096
    first = observations(log, "context_preflight")[0]
    assert first["allowed"] and first["samples"] == 0
    assert first["estimated_total"] == first["estimate"] + 4096
    assert first["system_prompt_bytes"] > 0 and first["tool_schema_json_bytes"] > 0
    assert "context_calibration" not in a.skill_state
    previous = copy.deepcopy(a.skill_state["last_request"])
    long = "evidence " * window
    with pytest.raises(budget.BudgetSizeError, match="not sent"):
        await turn(a, streaming, long)
    assert a.skill_state["last_request"] == previous
    assert any(m["content"] == long for m in a.conversation)
    assert len(p.calls) == 1 and len(observations(log, "context_request")) == 1
    assert not observations(log, "context_preflight")[-1]["allowed"]
    fake.execute.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_tool_growth_stops_before_second_send_without_repeating_the_tool(streaming):
    a, p, fake, log = prepared([message(tools=[tool("lamb help")])])
    fake.execute.return_value = ShellResult(True, data="history" * 25000)
    with pytest.raises(budget.BudgetSizeError):
        await turn(a, streaming)
    assert len(p.calls) == 1
    fake.execute.assert_awaited_once()
    check = observations(log, "context_preflight")
    assert [r["allowed"] for r in check] == [True, False]
    assert check[-1]["tool_results"][0]["command"] == "help"
    assert check[-1]["tool_result_content_bytes"] > 150000
    assert a.tool_audit[0]["success"]
    assert a.conversation[-1]["role"] == "tool"


@pytest.mark.anyio
async def test_huge_schema_or_fixed_prefix_fails_before_network():
    for key in ("schema", "prefix"):
        a, p, _, log = prepared([])
        if key == "prefix":
            a.system_prompt = "large fixed prefix" * 12000
        schema = [{"description": "tool schema" * 20000}] if key == "schema" else []
        with patch("lamb.aac.agent.loop.TOOL_DEFINITIONS", schema), pytest.raises(budget.BudgetSizeError):
            await a.chat("hello")
        assert p.calls == []
        row = observations(log, "context_preflight")[0]
        assert row["tool_schema_json_bytes" if key == "schema" else "system_prompt_bytes"] > 200000


@pytest.mark.anyio
async def test_operating_limit_and_both_reserves_decide_fit():
    for reason, permitted in [(0, True), (20000, False)]:
        a, p, _, _ = prepared([message("reply")], window=65536, operating_limit=27000, reasoning_reserve=reason)
        if permitted:
            assert await a.chat("question") == "reply"
        else:
            with pytest.raises(budget.BudgetSizeError):
                await a.chat("question")
        assert len(p.calls) == int(permitted)


def test_calibration_reuses_only_an_exact_endpoint_prompt_and_tool_schema():
    bound = limits()
    state = {}
    req = {"model": "fixture", "messages": [{"role":"system", "content":"lesson " * 2000}],
           "tools":[{"function":{"name":"first"}}]}
    first = budget.prepare(req, bound, state)
    budget.observe(state, bound, first, {"prompt_tokens": 2400}, req)
    extended = copy.deepcopy(req)
    extended["messages"].append({"role": "user", "content": "continue"})
    next_row = budget.prepare(extended, bound, state)
    assert next_row["prefix_prompt_tokens"] == 2400
    assert 2400 < next_row["estimate"] < first["estimate"]
    assert "lesson" not in json.dumps(state)
    snapshot = copy.deepcopy(state)
    for usage in (None, {}, {"prompt_tokens": 0}, {"prompt_tokens": 450}):
        budget.observe(state, bound, next_row, usage, extended)
        assert state == snapshot
    for target in ("endpoint", "model", "prefix", "schema"):
        changed, new_budget = copy.deepcopy(extended), copy.deepcopy(bound)
        if target == "endpoint":
            new_budget["endpoint_id"] = "other"
        if target == "model":
            new_budget["model"] = changed["model"] = "other"
        if target == "prefix":
            changed["messages"][0]["content"] = "different"
        if target == "schema":
            changed["tools"][0]["function"]["name"] = "other"
        sizing = budget.prepare(changed, new_budget, state)
        assert sizing["prefix_prompt_tokens"] == 0
        assert sizing["samples"] == int(target in {"prefix", "schema"})
    # A heavier tokenizer raises the envelope even on a different next prompt.
    budget.observe(state, bound, next_row, {"prompt_tokens": 2 * next_row["basis"]}, extended)
    changed = {"model": "fixture", "messages": [{"role":"user","content":"new"}]}
    assert budget.prepare(changed, bound, state)["estimate"] > 1.9 * budget.prepare(changed, bound)["estimate"]


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_usage_observed_even_when_logging_disabled(streaming):
    a, p, _, _ = prepared([])
    a.session_logger = None

    class WithUsage(FakeStream):
        async def __aiter__(self):
            async for row in super().__aiter__():
                yield row
            yield N(choices=[], usage={"prompt_tokens": 6100})

    reply = message("measured")
    p.chat.completions.create = AsyncMock(return_value=WithUsage(reply) if streaming else
        N(usage={"prompt_tokens": 6100}, choices=[N(message=reply)]))
    await turn(a, streaming)
    known = a.skill_state["context_calibration"]
    assert known["prompt_tokens"] == 6100 and len(known["ratios"]) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_truncated_output_never_becomes_an_executable_tool(streaming):
    a, p, fake, log = prepared([])
    proposed = message(tools=[tool("lamb help")])

    class Limited(FakeStream):
        async def __aiter__(self):
            async for row in super().__aiter__():
                yield row
            yield N(choices=[N(finish_reason="length", delta=N(content=None, tool_calls=None))])

    response = Limited(proposed) if streaming else N(choices=[N(message=proposed, finish_reason="length")])
    p.chat.completions.create = AsyncMock(return_value=response)
    with pytest.raises(budget.OutputLimitError):
        await turn(a, streaming)
    fake.execute.assert_not_awaited()
    assert a.pending_action is None
    if streaming:
        assert response.closed
    assert observations(log, "context_response")[-1]["outcome"] == "output_limited"


@pytest.mark.anyio
async def test_stream_options_retry_has_its_own_preflight_and_request_identity():
    a, p, _, log = prepared([])
    p.base_url = "http://independent/v1"
    p._lamb_context_budget = limits(model="fake", url=p.base_url)
    unsupported = BadRequestError("no usage", response=httpx.Response(400, request=httpx.Request("POST", p.base_url)),
                                  body={"message":"unsupported stream_options"})
    p.chat.completions.create = AsyncMock(side_effect=[unsupported, FakeStream(message("ready"))])
    with patch("lamb.aac.agent.loop._STREAM_USAGE_UNSUPPORTED", {}):
        assert await turn(a, True) == "ready"
    seen = observations(log, "context_preflight")
    sent = observations(log, "context_request")
    assert len(seen) == len(sent) == 2
    assert [r["request_id"] for r in sent] == [r["request_id"] for r in seen]
    assert seen[0]["request_id"] != seen[1]["request_id"]
    assert seen[0]["request_json_bytes"] > seen[1]["request_json_bytes"]


@pytest.mark.anyio
async def test_real_provider_size_failure_is_distinct_from_a_local_stop():
    from tests.test_aac_context_metrics import rejection
    a, p, _, log = prepared([rejection()])
    with pytest.raises(ContextSizeError) as error:
        await turn(a, False)
    assert type(error.value) is ContextSizeError
    assert len(p.calls) == 1
    assert observations(log, "context_response")[-1]["outcome"] == "context_rejected"


@pytest.mark.anyio
async def test_report_distinguishes_stops_low_usage_and_observed_overruns(tmp_path, monkeypatch):
    from pathlib import Path
    from lamb.aac.context_report import summarize
    from lamb.aac.session_logger import SessionLogger

    monkeypatch.setenv("AAC_LOG_PATH", str(tmp_path))
    monkeypatch.setenv("AAC_SESSION_LOGGING", "true")
    a, p, _, _ = prepared([])
    a.session_logger = SessionLogger("sizing", "fixture@example.invalid", 1)
    p.chat.completions.create = AsyncMock(side_effect=[
        N(usage={"prompt_tokens": 13000}, choices=[N(message=message("first"))]),
        N(usage={"prompt_tokens": 450}, choices=[N(message=message("second"))]),
    ])
    await a.chat("one")
    await a.chat("two")
    with pytest.raises(budget.BudgetSizeError):
        await a.chat("too large" * 40000)
    assert p.chat.completions.create.await_count == 2
    path = Path(a.session_logger.log_path)
    report = summarize([path, path])
    preflight = report["preflight"]
    assert report["requests"] == 2
    assert preflight["attempts"] == 3 and preflight["stopped_before_send"] == 1
    assert preflight["matched_prompt_usage"] == 2 and preflight["prompts_above_estimate"] == 1
    assert preflight["suspected_prefix_truncations"] == 1
    assert a.skill_state["context_calibration"]["prompt_tokens"] == 13000
    assert "too large" not in json.dumps(preflight)


@pytest.mark.anyio
async def test_every_round_is_checked_and_a_stable_history_uses_the_same_limits():
    rounds = [message(tools=[tool("lamb help", ident=str(i))]) for i in range(9)]
    a, p, fake, log = prepared([*rounds, message("done")])
    assert await turn(a, True) == "done"
    assert len(p.calls) == 10 and fake.execute.await_count == 9
    checks = observations(log, "context_preflight")
    assert len(checks) == 10 and all(row["allowed"] for row in checks)
    assert [row["tool_round"] for row in checks] == list(range(10))
    assert checks[-1]["estimated_total"] > checks[0]["estimated_total"]
    assert all(req.get("max_tokens") == 4096 for req in p.calls)


@pytest.mark.anyio
async def test_answered_tool_history_is_reduced_before_sizing(tmp_path, monkeypatch):
    from tests.test_aac_turn_projection import history
    from lamb.aac.result_store import provider_messages
    from lamb.aac.liteshell.shell import LiteShell

    monkeypatch.setenv("LAMB_DB_PATH", str(tmp_path.resolve()))
    a, p, _, log = prepared([message("fit")])
    a.conversation = history(LiteShell("", "fixture", "fixture@example.invalid", 1, user_id=1))
    original = provider_messages(a.conversation)
    assert await a.chat("continue") == "fit"
    size = observations(log, "context_preflight")[0]
    unprojected = copy.deepcopy(p.calls[0])
    unprojected["messages"][2] = original[1]
    full = budget.prepare(unprojected, p._lamb_context_budget)
    assert full["estimated_total"] > size["estimated_total"]
    p._lamb_context_budget["operating_limit"] = size["estimated_total"]
    projected = budget.prepare(copy.deepcopy(p.calls[0]), p._lamb_context_budget)
    assert projected["allowed"]
    assert not budget.prepare(unprojected, p._lamb_context_budget)["allowed"]


@pytest.mark.anyio
async def test_same_destination_helpers_cannot_skip_a_budget_before_opening_a_client():
    from lamb.aac.approvals import small_model_sentence
    from lamb.aac.translation import translate
    from lamb.moodle.reading import helper_call
    from lamb.aac.helper_model import small_fast_target

    selected = {"provider": "ollama", "model": "fixture"}
    configured = limits(operating_limit=4097)
    aac = {**selected, "utility_provider": "ollama", "utility_model": "fixture", "context_budget": configured}
    provider = {"base_url": "http://fixture", "enabled": True, "models": ["fixture"]}
    setup = {"providers": {"ollama": provider}, "aac": aac}
    resolver = N(organization={"config": {"setups": {"default": setup}}},
                 get_provider_config=lambda _: provider, get_small_fast_model_config=lambda: selected)
    with patch("lamb.completions.org_config_resolver.OrganizationConfigResolver", return_value=resolver), \
         patch("openai.OpenAI") as sync, patch("openai.AsyncOpenAI") as asynchronous:
        target = small_fast_target("user@test")
        assert target["context_budget"] == configured
        with pytest.raises(ValueError, match="configured model window"):
            await small_model_sentence("user@test", "ca", {"value": "review text"})
        with pytest.raises(ValueError, match="configured model window"):
            helper_call(target, "Read", "passage")
        sync.assert_not_called()
        asynchronous.assert_not_called()
    with patch("lamb.aac.translation.translation_request", return_value=("term", "en", {})), \
         patch("lamb.aac.translation.OrganizationConfigResolver", return_value=resolver), \
         patch("lamb.aac.translation.AsyncOpenAI") as translate_client:
        with pytest.raises(ValueError, match="configured model window"):
            await translate({}, "u@test", "term", {})
        translate_client.assert_not_called()
    assert budget.utility_budget(aac, "ollama", "other", "http://fixture") is None
    with pytest.raises(ValueError, match="output limit"):
        budget.complete_message(N(choices=[N(finish_reason="length")]))


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_last_check_runs_on_the_actual_sdk_endpoint(streaming):
    a, p, fake, log = prepared([message("not sent")])
    p.base_url = httpx.URL("http://replacement/v1/")
    with pytest.raises(ValueError, match="different endpoint"):
        await turn(a, streaming)
    assert p.calls == []
    assert observations(log, "context_request") == []
    assert budget.endpoint_id("ollama", "http://FIXTURE:80/") == budget.endpoint_id(
        "ollama", httpx.URL("http://fixture/v1/")
    )
