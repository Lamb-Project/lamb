"""Per-model context selection at the Ollama request boundary and in org API settings."""
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from creator_interface import api_status_checker, organization_router as router
from lamb.completions.connectors import ollama
from tests.test_ollama_transport import Reply
from tests.test_openai_endpoint_defaults import organization


def configured(monkeypatch, windows=None):
    org, resolver = organization(monkeypatch)
    setup = org["config"]["setups"]["default"]
    setup["providers"]["ollama"].update(enabled=True, models=["big:1", "tiny"], default_model="tiny")
    setup["global_default_model"] = {"provider": "ollama", "model": "big:1"}
    setup["small_fast_model"] = {"provider": "ollama", "model": "tiny"}
    if windows is not None:
        setup["providers"]["ollama"]["context_windows"] = windows
    monkeypatch.setattr(ollama, "OrganizationConfigResolver", lambda owner: resolver)
    upstream = Reply()
    monkeypatch.setattr(ollama, "_get_ollama_session", lambda base: upstream)
    return org, upstream


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("name, fast, expected, size", [
    ("big:1", False, "big:1", 32768),
    ("tiny", False, "tiny", 8192),
    ("big:1", True, "tiny", 8192),
    ("retired", False, "big:1", 32768),
])
async def test_context_is_bound_to_effective_model_and_cannot_be_chosen_by_student(
        monkeypatch, stream, name, fast, expected, size):
    _, upstream = configured(monkeypatch, {"big:1": 32768, "tiny": 8192, "retired": 128})
    body = {"options": {"num_ctx": 2000000}, "num_ctx": 123, "temperature": 0.7,
            "top_p": 0.82, "top_k": 12}
    response = await ollama.llm_connect([{"role": "user", "content": "Hello"}], stream=stream,
        body=body, llm=name, use_small_fast_model=fast, temperature_preset="lowest",
        assistant_owner="teacher@example.invalid")
    if stream:
        assert [piece async for piece in response[0]]
    sent, = upstream.payloads
    assert sent["model"] == expected
    assert sent["options"] == {"num_ctx": size, "temperature": 0, "top_p": 0.82, "top_k": 12}
    assert not {"top_p", "top_k", "num_ctx", "temperature"} & sent.keys()


@pytest.mark.asyncio
async def test_system_instructions_and_long_input_arrive_intact_with_the_requested_window(monkeypatch):
    _, upstream = configured(monkeypatch, {"big:1": 32768})
    # 20,000 GPT-2 reference tokens. Actual local tokenization varies by model.
    text = " sentence" * 20000
    messages = [{"role": "system", "content": "Reply only with the word LEMON."},
                {"role": "user", "content": text}]
    for _ in range(2):
        await ollama.llm_connect(messages, False, {}, "big:1", "teacher@example.invalid",
                                 temperature_preset="lowest")
    first, second = upstream.payloads
    assert first == second and first["messages"] == messages
    assert first["options"] == {"temperature": 0, "num_ctx": 32768}


@pytest.mark.asyncio
@pytest.mark.parametrize("windows", [None, {}, {"tiny": 2048}, {"big:1": -3}, {"big:1": True},
                                    {"big:1": "n/a"}, ["legacy"]])
async def test_standard_has_a_window_even_with_no_sampling_overrides(monkeypatch, windows):
    _, upstream = configured(monkeypatch, windows)
    await ollama.llm_connect([{"role": "user", "content": "Hello"}], llm="big:1")
    assert upstream.payloads[0]["options"] == {"num_ctx": 4096}


@pytest.mark.asyncio
async def test_settings_isolated_edits_and_explicit_reset_survive_offline_discovery(monkeypatch):
    org, _ = configured(monkeypatch, {"tiny": 4096})
    before = copy.deepcopy(org["config"])
    monkeypatch.setattr(router, "verify_organization_admin_access",
                        AsyncMock(return_value={"organization": org, "organization_id": org["id"]}))
    save = Mock(return_value=True)
    monkeypatch.setattr(router.db_manager, "update_organization_config", save)
    monkeypatch.setattr(api_status_checker, "check_organization_api_status",
                        AsyncMock(return_value={"providers": {"ollama": {"status": "error"}}}))
    assert (await router.get_api_settings(SimpleNamespace()))["ollama_context_windows"] == {"tiny": 4096}
    windows = {"tiny": 8192, "big:1": 32768}
    for params, expected in [({"ollama_context_windows": windows}, windows), ({}, windows),
                             ({"ollama_context_windows": {}}, {})]:
        await router.update_api_settings(SimpleNamespace(), router.OrgAdminApiSettings(**params))
        saved = copy.deepcopy(before)
        saved["setups"]["default"]["providers"]["ollama"]["context_windows"] = expected
        save.assert_called_once_with(org["id"], saved)
        save.reset_mock()
        org["config"] = saved
        settings = await router.get_api_settings(SimpleNamespace())
        assert settings["ollama_context_windows"] == expected
        assert settings["ollama_context_default"] == 4096


@pytest.mark.parametrize("windows", [[], {"": 8192}, {"  ": 4096}, {"bad": True}, {"bad": "4096"},
                                     {"bad": -42}, {"bad": 1.2}, {"bad": 0}, {"bad": 2**31}])
def test_bad_admin_inputs_are_refused(windows):
    with pytest.raises(ValidationError):
        router.OrgAdminApiSettings(ollama_context_windows=windows)
