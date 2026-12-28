"""Only the original template contains active substitution slots."""
import json
from types import SimpleNamespace

import pytest

from lamb.completions.pps.simple_augment import prompt_processor


def render(template, text, context, vision=False):
    assistant = SimpleNamespace(
        prompt_template=template, system_prompt="Role",
        metadata=json.dumps({"capabilities": {"vision": vision}}),
    )
    history = [{"role": "assistant", "content": "Earlier {context}"}]
    req = {"messages": history + [{"role": "user", "content": text}]}
    result = prompt_processor(req, assistant, context)
    assert result[:2] == [{"role": "system", "content": "Role"}, *history]
    return result[-1]["content"]


@pytest.mark.parametrize("kind", ["text", "vision", "text-only"])
@pytest.mark.parametrize("context", [None, {"context": "Excerpt {user_input}", "sources": [{"title": "Notes"}]}])
def test_literal_text_and_nontext_parts(kind, context):
    question = r"Explain {context} and {user_input} in C:\new\1."
    image = {"type": "image_url", "image_url": {"url": "synthetic-image"}}
    payload = question if kind == "text" else [{"type": "text", "text": question}, image]
    rendered = render("Notes={context} Question={user_input}", payload, context, kind == "vision")
    if kind == "vision":
        assert rendered[1:] == [image]
        rendered = rendered[0]["text"]
    assert isinstance(rendered, str)
    assert rendered.endswith("Question=\n\n" + question + "\n\n")
    assert rendered.count("Excerpt {user_input}") == int(bool(context))
    assert rendered.count("## Available Sources") == int(bool(context))


def test_template_without_context_keeps_that_word_in_the_question():
    assert render("{user_input}", "What is {context}?", {"context": "Example"}) == "\n\nWhat is {context}?\n\n"


def test_repeated_slots_in_the_template_and_unrecognized_text():
    result = render("{user_input}|{user_input}|{context}|{unrecognized}", r"\g<1>", r"notes\1")
    assert result == "\n\n\\g<1>\n\n|\n\n\\g<1>\n\n|\n\nnotes\\1\n\n|{unrecognized}"


def test_matching_source_strings_stay_literal():
    result = render("{context}", "Question", {"context": "{user_input}", "sources": [{"title": "{context}"}]})
    assert result == "\n\n{user_input}\n\n## Available Sources\n\n1. {context} (no link)\n\n\n"


def test_only_a_source_without_a_link_says_so():
    linked = {"title": "Web page", "url": "https://example.test/page"}
    text = render("{context}", "Question", {"context": "Text", "sources": [{"title": "notes.pdf, p. 4"}, linked]})
    assert "1. notes.pdf, p. 4 (no link)\n2. [Web page](https://example.test/page)\n" in text
    assert "no link" not in render("{context}", "Question", {"context": "Text", "sources": [linked]})
