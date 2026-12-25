"""Processor-specific starters work with the current assistant contract (#217)."""
import asyncio
import importlib

from lamb.completions.prompt_starters import rag_prompt_starters
from lamb.services.assistant_config_rules import config_errors, CONTEXT_RAG, OLD_RAG


def test_all_shipped_starters_are_valid_and_have_independent_keywords(monkeypatch):
    from lamb.completions import main

    processors = {key: importlib.import_module(f"lamb.completions.rag.{key}").rag_processor
                  for key in CONTEXT_RAG | {"no_rag"}}
    monkeypatch.setattr(main, "load_plugins", lambda kind: processors if kind == "rag" else {})
    advertised = asyncio.run(main.list_processors_and_connectors(auth=None))
    assert set(advertised["rag_processors"]) == {"no_rag", "context_aware_rag", "rubric_rag"} == set(processors) - OLD_RAG
    starters = advertised["rag_prompt_starters"]
    assert starters.keys() == set(advertised["rag_processors"])
    for key, entry in starters.items():
        assert entry["keyword"] == key
        templates = entry["templates"]
        assert set(templates) == {"en", "es", "ca", "eu"}
        for template in templates.values():
            assert not config_errors({"rag_processor": key, "rubric_id": 1, "file_path": "source"}, template, "1")
            if key in {"no_rag", "rubric_rag"}:
                assert template == "{user_input}"
            else:
                assert template.count("{context}") == template.count("{user_input}") == 1
                assert len(set(templates.values())) == 4


def test_disabled_and_undeclared_plugins_provide_no_suggestions(monkeypatch):
    from lamb.completions.rag import no_rag, simple_rag

    monkeypatch.delattr(no_rag, "PROMPT_TEMPLATES")
    assert simple_rag.PROMPT_TEMPLATES
    assert rag_prompt_starters(["no_rag", "unknown", "../simple_rag"]) == {}


def test_invalid_localization_does_not_discard_working_languages(monkeypatch):
    from lamb.completions.rag import simple_rag

    valid = "{context} {user_input}"
    monkeypatch.setattr(simple_rag, "PROMPT_TEMPLATES", {
        "pt-BR": valid, "en": "{user_input}", "ca": 1, "es": "{context}",
        "abc_XX": valid, 1: valid, "eu": valid * 512,
    })
    assert rag_prompt_starters(["simple_rag"])["simple_rag"]["templates"] == {"pt-br": valid}
    monkeypatch.setattr(simple_rag, "PROMPT_TEMPLATES", "bad")
    assert rag_prompt_starters(["simple_rag"]) == {}
