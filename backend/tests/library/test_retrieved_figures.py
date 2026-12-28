"""From a real PDF to the pictures of the passages that a search finds."""
from base64 import b64decode

import pytest

from lamb.knowledge import figures, operations
from lamb.knowledge.completion import retrieve
from lamb.library import operations as library_operations
from tests.library.test_knowledge_bases import illustrated, new_base, provider, queue, settled  # noqa: F401

pytestmark = pytest.mark.asyncio
QUESTION = [{"role": "user", "content": "Which layer comes first?"}]


def sent(messages):
    return [part["image_url"]["url"] for part in messages[-1]["content"] if part["type"] == "image_url"]


async def test_a_figure_goes_once_with_its_passage(queue, library, provider):  # noqa: F811
    item, kb = await illustrated(queue, library), new_base(provider)
    operations.add(kb, [item], library["id"])
    await settled(kb)
    # The sand filter is on two pages. The logo of every page is not a figure of the text.
    found = await retrieve([kb], "sand filter pump water", 10, None)
    names = [figure["name"] for figure in found["figures"]]
    assert len(names) == len(set(names)) and "images/" not in found["context"]
    sand = next(figure for figure in found["figures"] if "sand filter" in figure["description"])
    assert f"[Source: {sand['source']}]" in found["context"] and f"[Figure: {sand['description']}]" in found["context"]

    messages = figures.attach(QUESTION, [sand])
    question, introduction, label, picture = messages[0]["content"]
    assert question["text"] == QUESTION[0]["content"] and introduction["text"] == figures.INTRODUCTION + figures.IN_WORDS
    assert label["text"] == f"[Source: {sand['source']}] [Figure: {sand['description']}]"
    stored = library_operations.read(library["id"], item, f"content/images/{sand['name']}")
    with open(stored.path, "rb") as file:
        assert b64decode(picture["image_url"]["url"].removeprefix("data:image/png;base64,")) == file.read()
    assert figures.without(messages) == QUESTION
    assert "base64" not in str(figures.attach(QUESTION, [sand], preview=True))

    # Left out by the teacher: not sent, although the old passages may still answer.
    library_operations.correct_item(library["id"], item, figures={sand["name"]: ""})
    assert figures.attach(QUESTION, [sand]) == QUESTION
    library_operations.correct_item(library["id"], item, figures={sand["name"]: None})
    assert len(sent(figures.attach(QUESTION, [sand]))) == 1

    # A passage without figures, a figure that is gone and an unreadable name leave the text alone.
    assert (await retrieve([kb], "laboratory closes safety rules", 1, None))["figures"] == []
    for name in ("gone.png", "../../metadata.json"):
        assert figures.attach(QUESTION, [{**sand, "name": name}]) == QUESTION


async def test_the_limits(monkeypatch):
    rows = [{"name": str(number), "source": "Guide", "description": f"Chart {number}"} for number in range(9)]
    monkeypatch.setattr(figures, "_read", lambda figure: ("image/png", b"x" * 10))
    assert len(sent(figures.attach(QUESTION, rows))) == figures.MAX_FIGURES
    monkeypatch.setattr(figures, "MAX_TOTAL", 25)
    assert len(sent(figures.attach(QUESTION, rows))) == 2
    # What the user attached stays in its place, before the figures.
    own = {"type": "image_url", "image_url": {"url": "data:image/png;base64,b3du"}}
    asked = [{"role": "user", "content": [{"type": "text", "text": "And this?"}, own]}]
    messages = figures.attach(asked, rows[:1])
    assert sent(messages)[0] == own["image_url"]["url"] and len(sent(messages)) == 2
    assert figures.without(messages) == asked
