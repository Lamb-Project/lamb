"""Passages account for the whole document and know where they come from."""
import re

import pytest

from lamb.knowledge.chunking import CONTEXT_BYTES, for_embedding, size, split
from lamb.library.services.content_service import FIGURE

LOREM = "The river carries cold water from the mountains to the plain, and the mills use it. "


def words(text):
    return re.findall(r"\w+", text)


def test_sections_keep_their_text_and_headings():
    # The document of issue 655: text before the first heading, and at levels above and below the usual one.
    text = ("ALPHA opens.\n\n# Course\n\nBRAVO here.\n\n## Unit one\n\n" + LOREM * 12 +
            "\n\n### Detail\n\nCHARLIE deep.\n\n" + LOREM * 12 + "\n\n## Unit two\n\nDELTA ends.")
    found = split([(None, text)], 900)
    assert words(" ".join(passage.text for passage in found)) == words(text)
    # Short neighbours share a passage, named by the headings they have in common.
    assert next(p for p in found if "CHARLIE" in p.text).headings == ("Course", "Unit one")
    assert found[-1].headings == ("Course",) and "## Unit two" in found[-1].text
    assert all(size(passage.text) <= 900 + CONTEXT_BYTES for passage in found)


def test_pages_are_physical_and_a_blank_one_counts():
    pages = [(1, "# One\n\n" + LOREM * 20), (2, ""), (3, "before\n\n---\n\nafter " + LOREM * 20), (4, "short")]
    found = split(pages, 600)
    assert found[0].first_page == 1
    assert next(p for p in found if "after" in p.text).first_page == 3
    assert found[-1].last_page == 4
    assert {p.first_page for p in found} == {1, 3}
    assert words(" ".join(p.text for p in found)) == words(" ".join(text for _, text in pages))


def test_a_long_table_repeats_its_header_and_never_cuts_a_row():
    rows = [f"| Mill {number} | {number * 7} litres |" for number in range(120)]
    found = split([(5, "\n".join(["| Place | Water |", "| --- | --- |", *rows]))], 500)
    assert len(found) > 3
    assert all(p.text.startswith("| Place | Water |\n| --- | --- |") for p in found)
    assert [line for p in found for line in p.text.split("\n")[2:]] == rows


def test_code_is_not_read_as_headings():
    found = split([(None, "# Real\n\n```python\n# a comment\n\nx = 1\n```\n\nafter")], 1200)
    assert found[0].headings == ("Real",)
    assert "# a comment\n\nx = 1" in found[0].text


@pytest.mark.parametrize("text", ["水力發電廠" * 3000, "x" * 9000, "|" + "a" * 9000, "# " + "h" * 5000])
def test_any_text_fits_the_model(text):
    found = split([(1, text)], 1200)
    assert all(size(p.text) <= 1200 + CONTEXT_BYTES for p in found)
    assert all(size(for_embedding("t" * 900, p)) <= 1200 + 2 * CONTEXT_BYTES + 2 for p in found)
    assert "".join(words(" ".join(p.text for p in found))) == "".join(words(text))


def test_nothing_to_say():
    assert split([(1, "  \n\n"), (2, "")], 1200) == []
    assert [p.text for p in split([(None, "# Only a title")], 1200)] == ["# Only a title"]


def test_the_model_reads_words_not_addresses():
    passage = split([(None, '# Water\n\nSee ![Diagram of a mill](/docs/1/2/3/content/images/img_001.png) and '
                            '[the guide](https://example.org/very/long).')], 1200)[0]
    text = for_embedding("Rivers.pdf", passage)
    assert text.startswith("Rivers.pdf > Water\n\n") and "Diagram of a mill" in text and "the guide" in text
    assert "/docs/" not in text and "example.org" not in text
    assert "/docs/1/2/3" in passage.text


@pytest.mark.parametrize("limit, caption", [
    (300, "Water enters by the upper channel and leaves by the lower one after turning the wheel. " * 7),
    (1200, "水從上渠流入，轉動水輪後由下渠流出。" * 40),
    (300, "short"),
])
@pytest.mark.parametrize("around", ["", LOREM * 4])
def test_a_long_description_does_not_lose_its_figure(limit, caption, around):
    address = "/docs/11111111-2222-3333-4444-555555555555/content/images/img_001.png"
    text = f"{around}![{caption}]({address}) {around}"
    found = split([(1, text)], limit)
    assert [match[3] for p in found for match in FIGURE.finditer(p.text)] == ["img_001.png"]
    assert all(size(p.text) <= limit + CONTEXT_BYTES for p in found)
    shown = next(match for p in found for match in FIGURE.finditer(p.text))
    assert shown[1] and caption.strip().startswith(shown[1])
    assert "".join(words(" ".join(p.text for p in found).replace(address, ""))) == "".join(words(text.replace(address, "")))


def test_an_example_of_code_about_pictures_stays_code():
    code = "```\n" + "![x](images/img_001.png) and more text here\n" * 20 + "```"
    assert "".join(p.text for p in split([(None, code)], 300)).count("![x](images/img_001.png)") >= 18
