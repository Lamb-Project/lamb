"""An assistant's choice is independent of the model used by LEGATUS itself."""
import json

import pytest

from lamb.aac.authorization import ActionAuthorizer
from lamb.aac.liteshell.shell import prepare_command
from lamb.aac.structured import render_step


def mock_shell():
    from tests.test_aac_authoring import Authoring
    return Authoring().shell()


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["default", "fast"])
async def test_command_round_trip_after_approval(role):
    shell, http = mock_shell()
    command, problems = render_step({
        "id": "make", "operation": "assistant create", "arguments": ["Tutor"],
        "options": {"model_role": role, "temperature": "high"},
    }, set())
    assert problems == []
    key, args, options, help_requested = prepare_command(command)
    assert key == "assistant.create" and options == {"model_role": role, "temperature": "high"}
    assert not help_requested and ActionAuthorizer().check(key) == "ask"
    assert not http.post.called
    result = await shell.execute(command)
    assert result.success, result.error
    body = http.post.call_args.kwargs["json"]
    md = json.loads(body["metadata"])
    assert md == {"model_role": role, "temperature": "high"}
    http.get.return_value = body
    result = await shell.execute("lamb assistant update 42 --temperature lowest")
    assert result.success, result.error
    assert json.loads(http.put.call_args.kwargs["json"]["metadata"]) == {"model_role": role, "temperature": "lowest"}


@pytest.mark.asyncio
@pytest.mark.parametrize(("old", "flags", "selection"), [
    ({"model_role": "fast"}, "--connector openai --llm river", {"connector": "openai", "llm": "river"}),
    ({"model_role": "fast"}, "--model-role default", {"model_role": "default"}),
    ({"connector": "openai", "llm": "river"}, "--model-role fast", {"model_role": "fast"}),
    ({"connector": "openai", "llm": "river"}, "--llm snow", {"connector": "openai", "llm": "snow"}),
])
async def test_shell_can_switch_both_ways_without_stale_preferences(old, flags, selection):
    shell, http = mock_shell()
    preserved = {"prompt_processor": "simple_augment", "rag_processor": "no_rag",
                 "temperature": "lowest", "capabilities": {"vision": True}, "extra": 123}
    http.get.return_value = {"name": "Test", "api_callback": json.dumps({**old, **preserved})}
    result = await shell.execute("lamb assistant update 42 " + flags)
    assert result.success, result.error
    assert json.loads(http.put.call_args.kwargs["json"]["metadata"]) == {**selection, **preserved}


@pytest.mark.parametrize("operation", ["create", "update"])
@pytest.mark.parametrize("options", [
    {"model_role": "experimental"},
    {"model-role": "default", "llm": "river"},
    {"model_role": "fast", "connector": "ollama"},
    {"model_role": "fast", "model-role": "default"},
])
def test_bad_plan_names_the_field_before_confirmation(operation, options):
    command, problems = render_step({"id": "select", "operation": "assistant " + operation,
                                     "arguments": ["42"], "options": options}, set())
    assert command is None and any(p["field"] == "options.model_role" for p in problems)


@pytest.mark.asyncio
@pytest.mark.parametrize("flags", ["--model-role fast --connector openai", "--model-role slow",
                                   "--model-role fast --llm snow"])
async def test_invalid_cli_choice_is_rejected_before_fetch_or_write(flags):
    shell, http = mock_shell()
    for operation in ["create", "update"]:
        command = "lamb assistant " + operation + " 42 " + flags
        with pytest.raises(ValueError, match="model_role"):
            prepare_command(command)
        result = await shell.execute(command)
        assert not result.success and "model_role" in result.error
    for method in (http.get, http.post, http.put):
        method.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("metadata", [{"model_role": "fast"}, "bad json", "[]"])
async def test_never_invent_a_provider_on_a_partial_switch(metadata):
    shell, http = mock_shell()
    http.get.return_value = {"name": "Test", "metadata": metadata}
    result = await shell.execute("lamb assistant update 42 --llm river")
    assert not result.success
    http.put.assert_not_called()
