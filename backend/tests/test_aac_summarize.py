"""Characterization tests for lamb.aac.agent.loop._summarize_result (#600).

These pin the CURRENT behavior, quirks included, so the function can be moved
into its own module (a handler table) without changing what it returns.
"""

from types import SimpleNamespace

import pytest

from lamb.aac.agent.loop import _summarize_result
from lamb.aac.liteshell.shell import ShellResult


def ok(data):
    return SimpleNamespace(error=None, data=data)


# --- guards before the action key is looked at ---

def test_none_result_is_empty():
    assert _summarize_result("assistant.get", None) == ""


def test_error_is_prefixed_and_cut_to_80_chars():
    assert _summarize_result("assistant.get", SimpleNamespace(error="boom", data={"a": 1})) == "error: boom"
    long = "x" * 100
    assert _summarize_result("anything", SimpleNamespace(error=long, data=None)) == "error: " + "x" * 80


def test_shell_result_error():
    result = ShellResult(success=False, error="not found")
    assert _summarize_result("assistant.get", result) == "error: not found"


def test_empty_error_string_falls_through_to_data():
    assert _summarize_result("test.add", SimpleNamespace(error="", data={"title": "T"})) == "title=T"


def test_no_error_attribute_still_reads_data():
    assert _summarize_result("test.add", SimpleNamespace(data={"title": "T"})) == "title=T"


def test_no_data_attribute_is_empty():
    assert _summarize_result("assistant.get", SimpleNamespace(error=None)) == ""


def test_data_none_is_empty():
    assert _summarize_result("assistant.get", ok(None)) == ""
    assert _summarize_result("assistant.get", ShellResult(success=True)) == ""


@pytest.mark.parametrize("key", [
    "assistant.get", "test.run", "test.scenarios", "test.cases", "model.list", "kb.list", "unknown.key", "",
])
def test_list_data_is_item_count_for_every_key(key):
    # The non-dict guard returns before the action-key branches, so the list
    # branches inside test.run / test.scenarios / model.list / kb.list are
    # unreachable with list data: every key says "N items".
    assert _summarize_result(key, ok([1, 2, 3])) == "3 items"
    assert _summarize_result(key, ok([])) == "0 items"


def test_shell_result_list_data():
    assert _summarize_result("kb.list", ShellResult(success=True, data=[{"id": 1}, {"id": 2}])) == "2 items"


@pytest.mark.parametrize("data, expected", [
    ("hello", "hello"),
    ("y" * 120, "y" * 80),
    (42, "42"),
    (3.5, "3.5"),
    (True, "True"),
    ((1, 2), "(1, 2)"),
])
def test_non_dict_non_list_is_str_cut_to_80(data, expected):
    assert _summarize_result("assistant.get", ok(data)) == expected


def test_empty_string_data_is_empty():
    assert _summarize_result("assistant.get", ok("")) == ""


# --- assistant.* ---

def test_assistant_get():
    d = {"name": "Tutor", "llm": "gpt-4o", "rag_processor": "simple_rag"}
    assert _summarize_result("assistant.get", ok(d)) == "name=Tutor, llm=gpt-4o, rag=simple_rag"


def test_assistant_get_defaults():
    assert _summarize_result("assistant.get", ok({"x": 1})) == "name=?, llm=?, rag=none"


def test_assistant_create():
    assert _summarize_result("assistant.create", ok({"assistant_id": 7, "name": "Tutor"})) == "created id=7, name=Tutor"
    assert _summarize_result("assistant.create", ok({"x": 1})) == "created id=?, name=?"


def test_assistant_update_with_updated_fields():
    d = {"updated_fields": ["name", "llm"]}
    assert _summarize_result("assistant.update", ok(d)) == "updated name, llm"


def test_assistant_update_with_empty_updated_fields():
    assert _summarize_result("assistant.update", ok({"updated_fields": []})) == "updated "


def test_assistant_update_without_updated_fields():
    assert _summarize_result("assistant.update", ok({"id": 1})) == "updated"


def test_assistant_update_non_string_fields_fall_back_to_keys():
    # ', '.join on ints raises inside the try: the keys fallback answers.
    assert _summarize_result("assistant.update", ok({"updated_fields": [1, 2]})) == "keys: updated_fields"


@pytest.mark.parametrize("key", ["assistant.publish", "assistant.unpublish"])
def test_assistant_publish_and_unpublish(key):
    assert _summarize_result(key, ok({"id": 5, "published": True})) == "assistant 5: published=True"
    assert _summarize_result(key, ok({"id": 5, "published": False})) == "assistant 5: published=False"
    assert _summarize_result(key, ok({"x": 1})) == "assistant ?: published=None"


def test_assistant_delete():
    assert _summarize_result("assistant.delete", ok({"message": "Assistant 3 deleted"})) == "Assistant 3 deleted"
    assert _summarize_result("assistant.delete", ok({"x": 1})) == "deleted"


def test_assistant_delete_returns_message_value_as_is():
    # Quirk: the message is returned unconverted, so a None or non-string
    # message comes back as that value, not as a string.
    assert _summarize_result("assistant.delete", ok({"message": None})) is None
    assert _summarize_result("assistant.delete", ok({"message": 3})) == 3


def test_assistant_config_with_capabilities():
    d = {"capabilities": {"connectors": {"openai": ["a", "b"], "ollama": ["c"], "bypass": "x"}}}
    assert _summarize_result("assistant.config", ok(d)) == "3 connectors, 3 models"


def test_assistant_config_without_capabilities_reads_top_level():
    d = {"connectors": {"openai": ["a", "b"]}}
    assert _summarize_result("assistant.config", ok(d)) == "1 connectors, 2 models"


def test_assistant_config_non_list_connector_values_count_zero_models():
    d = {"capabilities": {"connectors": {"a": {"models": ["m"]}, "b": None, "c": "m"}}}
    assert _summarize_result("assistant.config", ok(d)) == "3 connectors, 0 models"


def test_assistant_config_no_connectors():
    assert _summarize_result("assistant.config", ok({"capabilities": {}})) == "0 connectors, 0 models"
    assert _summarize_result("assistant.config", ok({"x": 1})) == "0 connectors, 0 models"


def test_assistant_config_non_dict_capabilities_falls_back_to_keys():
    d = {"capabilities": ["openai"], "other": 1, "third": 2, "fourth": 3}
    assert _summarize_result("assistant.config", ok(d)) == "keys: capabilities, other, third"


def test_assistant_debug_with_response():
    assert _summarize_result("assistant.debug", ok({"response": "abcde"})) == "context: 5 chars"


def test_assistant_debug_without_response():
    assert _summarize_result("assistant.debug", ok({"x": 1})) == "empty response"
    assert _summarize_result("assistant.debug", ok({"response": ""})) == "empty response"
    assert _summarize_result("assistant.debug", ok({"response": None})) == "empty response"


# --- rubric / test / model / kb ---

def test_rubric_get():
    d = {"title": "Essay", "rubric_data": {"criteria": [1, 2, 3]}}
    assert _summarize_result("rubric.get", ok(d)) == "title=Essay, 3 criteria"
    assert _summarize_result("rubric.get", ok({"x": 1})) == "title=?, 0 criteria"


def test_test_run_with_token_usage():
    d = {"token_usage": {"total_tokens": 123}, "elapsed_ms": 456.7}
    assert _summarize_result("test.run", ok(d)) == "tokens=123, 457ms"


def test_test_run_without_token_usage():
    assert _summarize_result("test.run", ok({"elapsed_ms": 12.4})) == "12ms"
    assert _summarize_result("test.run", ok({"token_usage": {"total_tokens": 0}, "elapsed_ms": 5})) == "5ms"
    assert _summarize_result("test.run", ok({"x": 1})) == "0ms"


def test_test_run_non_numeric_elapsed_falls_back_to_keys():
    assert _summarize_result("test.run", ok({"elapsed_ms": "slow", "a": 1})) == "keys: elapsed_ms, a"


def test_test_run_non_dict_token_usage_falls_back_to_keys():
    assert _summarize_result("test.run", ok({"token_usage": None, "elapsed_ms": 1})) == "keys: token_usage, elapsed_ms"


@pytest.mark.parametrize("key", ["test.scenarios", "test.cases", "model.list", "kb.list"])
def test_list_keys_with_dict_data_are_empty(key):
    assert _summarize_result(key, ok({"items": [1, 2]})) == ""


def test_test_add():
    assert _summarize_result("test.add", ok({"title": "Greeting"})) == "title=Greeting"
    assert _summarize_result("test.add", ok({"x": 1})) == "title=?"


def test_test_evaluate():
    assert _summarize_result("test.evaluate", ok({"verdict": "good"})) == "verdict=good"
    assert _summarize_result("test.evaluate", ok({"x": 1})) == "verdict=?"


def test_kb_get():
    d = {"name": "Physics", "files": ["a.pdf", "b.pdf"]}
    assert _summarize_result("kb.get", ok(d)) == "name=Physics, 2 files"
    assert _summarize_result("kb.get", ok({"x": 1})) == "name=?, 0 files"


def test_kb_get_non_sized_files_falls_back_to_keys():
    assert _summarize_result("kb.get", ok({"files": 3, "name": "K"})) == "keys: files, name"


def test_shell_result_success_dict():
    result = ShellResult(success=True, data={"name": "Physics", "files": []})
    assert _summarize_result("kb.get", result) == "name=Physics, 0 files"


# --- fallback ---

def test_unknown_key_shows_first_three_keys():
    d = {"a": 1, "b": 2, "c": 3, "d": 4}
    assert _summarize_result("unknown.key", ok(d)) == "keys: a, b, c"


def test_unknown_key_with_fewer_keys():
    assert _summarize_result("unknown.key", ok({"only": 1})) == "keys: only"


def test_empty_dict_unknown_key():
    assert _summarize_result("unknown.key", ok({})) == "keys: "


def test_fallback_with_non_string_keys_raises():
    # Quirk: the keys fallback is outside the try, so non-string keys raise.
    with pytest.raises(TypeError):
        _summarize_result("unknown.key", ok({1: "a"}))
