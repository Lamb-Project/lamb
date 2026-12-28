"""CLI contract for model roles. No request should pin a discovered role to a model."""
import json

import pytest
from rich.text import Text
from typer.testing import CliRunner

from lamb_cli.main import app

runner = CliRunner()
BASE = {"prompt_processor": "simple_augment", "rag_processor": "no_rag"}
NAMED = {"connector": "openai", "llm": "river"}
CAPS = {
    "model_roles": {"default": NAMED, "fast": {**NAMED, "uses_default": True}},
    "model_defaults": NAMED,
    "enabled_text_models": {"openai": ["river"]},
    "connectors": {
        "openai": {"available_llms": ["retired", "river"]},
        "retired": {"available_llms": ["obsolete"]},
    },
}


def submit(httpx_mock, args, stdin=None):
    result = runner.invoke(app, ["assistant", *args], input=stdin)
    assert result.exit_code == 0, (result.output, result.exception)
    return json.loads(json.loads(httpx_mock.get_requests()[-1].content)["metadata"])


def assert_role(md, value):
    assert md["model_role"] == value
    assert "connector" not in md and "llm" not in md


@pytest.mark.parametrize("role", ["fast", "default"])
def test_create_role_never_pins_physical_model(httpx_mock, mock_token, role):
    httpx_mock.add_response(json={"assistant_id": "42"})
    md = submit(httpx_mock, ["create", "Test", "--model-role", role, "--vision", "--temperature", "lowest"])
    assert_role(md, role)
    assert md["temperature"] == "lowest"
    assert md["capabilities"]["vision"] is True


def test_processor_flags_cannot_pin_the_default(httpx_mock, mock_token):
    httpx_mock.add_response(json={"config": {**NAMED, **BASE}})
    httpx_mock.add_response(json={"assistant_id": "42"})
    md = submit(httpx_mock, ["create", "Test", "--rag-processor", "no_rag"])
    assert_role(md, "default")


@pytest.mark.parametrize("command", ["create", "update"])
@pytest.mark.parametrize("flags", [
    ["--model-role", "wrong"], ["--model-role", "fast", "--llm", "retired"],
    ["--connector", "openai", "--model-role", "default"],
    ["--model-role", "fast", "--interactive"],
])
def test_bad_options_rejected_before_fetch(httpx_mock, mock_token, command, flags):
    result = runner.invoke(app, ["assistant", command, "42", *flags])
    assert result.exit_code == 2, result.output
    # Rich can insert colour sequences inside an option name on CI runners.
    message = Text.from_ansi(result.output).plain.replace("─", "-").replace("\u00ad", "").lower()
    assert "model-role" in message or "model role" in message
    assert not httpx_mock.get_requests()


@pytest.mark.parametrize(("before", "flags", "after"), [
    (NAMED, ["--model-role", "fast", "--random-filter"], {"model_role": "fast"}),
    ({"model_role": "fast"}, ["--model-role", "default"], {"model_role": "default"}),
    ({"model_role": "fast"}, ["--temperature", "high"], {"model_role": "fast"}),
    ({"model_role": "default"}, ["--connector", "openai", "--llm", "river", "--random-filter"], NAMED),
])
def test_updates_preserve_other_metadata_and_remove_obsolete_keys(httpx_mock, mock_token, before, flags, after):
    other = {"file_path": "same-file", "capabilities": {"vision": True, "other": 14}, "plugin": {"version": 2}}
    httpx_mock.add_response(json={"name": "Test", "api_callback": json.dumps({**BASE, **before, **other})})
    httpx_mock.add_response(json={"message": "Updated"})
    md = submit(httpx_mock, ["update", "42", *flags])
    assert {k:md[k] for k in ("connector", "llm", "model_role") if k in md} == after
    assert md["file_path"] == other["file_path"] and md["plugin"] == other["plugin"]
    assert md["capabilities"]["other"] == 14 and md["capabilities"]["vision"] is True


def test_update_from_role_needs_both_model_and_connector(httpx_mock, mock_token):
    httpx_mock.add_response(json={"name": "Test", "metadata": {**BASE, "model_role": "fast"}})
    result = runner.invoke(app, ["assistant", "update", "42", "--llm", "river"])
    assert result.exit_code == 2
    assert [r.method for r in httpx_mock.get_requests()] == ["GET"]


@pytest.mark.parametrize(("choices", "selection"), [
    ("1", {"model_role": "default"}), ("2", {"model_role": "fast"}), ("3\n1\n1", NAMED)
])
def test_wizard_only_offers_enabled_named_choices(httpx_mock, mock_token, choices, selection):
    httpx_mock.add_response(json=CAPS)
    httpx_mock.add_response(json={"config": {**NAMED, **BASE}})
    httpx_mock.add_response(json={"assistant_id": "42"})
    md = submit(httpx_mock, ["create", "Test", "--interactive"], choices+"\n1\n1\nn\nn\n")
    assert {k:md[k] for k in ("connector", "llm", "model_role") if k in md} == selection


def test_show_and_export_keep_roles(httpx_mock, mock_token):
    assistant = {"name": "Test", "api_callback": json.dumps({**BASE, "model_role": "fast"})}
    httpx_mock.add_response(json=assistant)
    httpx_mock.add_response(json=assistant)
    result = runner.invoke(app, ["assistant", "get", "42", "-o", "json"])
    assert result.exit_code == 0
    assert json.loads(result.output)["model_role"] == "fast"
    export = runner.invoke(app, ["assistant", "export", "42"])
    assert json.loads(export.output) == assistant


def test_config_reports_when_fast_follows_default(httpx_mock, mock_token):
    httpx_mock.add_response(json=CAPS)
    httpx_mock.add_response(json={"config": BASE})
    result = runner.invoke(app, ["assistant", "config"])
    assert result.exit_code == 0
    text = result.output + getattr(result, "stderr", "")
    assert "Fast" in text and "uses Default" in text
    assert "retired" not in text and "obsolete" not in text

@pytest.mark.parametrize("old", ["broken", '["not an object"]'])
def test_invalid_metadata_cannot_be_overwritten(httpx_mock, mock_token, old):
    httpx_mock.add_response(json={"name": "Test", "metadata": old})
    result = runner.invoke(app, ["assistant", "update", "42", "--model-role", "fast"])
    assert result.exit_code == 2
    assert [r.method for r in httpx_mock.get_requests()] == ["GET"]


@pytest.mark.parametrize(("old", "after"), [
    ({"model_role": "fast"}, {"model_role": "fast"}),
    ({"connector": "openai", "llm": "retired"}, {"model_role": "default"}),
    ({"connector": "openai", "llm": "river"}, {"connector": "openai", "llm": "river"}),
])
def test_wizard_edit_defaults_keep_valid_choices_and_extra_metadata(httpx_mock, mock_token, old, after):
    metadata = {**BASE, **old, "plugin": {"x": 1}, "capabilities": {"vision": True, "extra_flag": 5}}
    httpx_mock.add_response(json={"name": "Test", "metadata": metadata})
    httpx_mock.add_response(json=CAPS)
    httpx_mock.add_response(json={"config": {**NAMED, **BASE}})
    httpx_mock.add_response(json={"message": "Updated"})
    md = submit(httpx_mock, ["update", "42", "--interactive"], "\n"*7)
    assert {k:md[k] for k in ("connector", "llm", "model_role") if k in md} == after
    assert md["plugin"] == metadata["plugin"]
    assert md["capabilities"]["vision"] is True and md["capabilities"]["extra_flag"] == 5


def test_wizard_keeps_document_figures_without_search(httpx_mock, mock_token):
    metadata = {**BASE, "model_role": "default", "fixed_document": "guide",
                "capabilities": {"vision": True, "retrieved_images": True}}
    httpx_mock.add_response(json={"name": "Test", "metadata": metadata})
    httpx_mock.add_response(json={**CAPS, "retrieved_images": True})
    httpx_mock.add_response(json={"config": {**NAMED, **BASE}})
    httpx_mock.add_response(json={"message": "Updated"})
    md = submit(httpx_mock, ["update", "42", "--interactive"], "\n"*7)
    assert md["fixed_document"] == "guide" and md["rag_processor"] == "no_rag"
    assert md["capabilities"]["retrieved_images"] is True


def test_outage_and_missing_policy_do_not_retire_a_named_preference(httpx_mock, mock_token):
    httpx_mock.add_response(json={"name": "Test", "metadata": {**BASE, **NAMED}})
    httpx_mock.add_response(status_code=503, json={"detail":"discovery timeout"})
    httpx_mock.add_response(json={"config": BASE})
    httpx_mock.add_response(json={"message": "Updated"})
    md = submit(httpx_mock, ["update", "42", "--interactive"], "\n"*7)
    assert {k: md[k] for k in NAMED} == NAMED
    assert "model_role" not in md
