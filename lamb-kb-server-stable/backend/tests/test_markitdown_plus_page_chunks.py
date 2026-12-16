"""Unit tests for the by-page chunking of the MarkItDown Plus ingest plugin.

The PDF conversion writes one HTML comment per page (``<!-- Page N -->``). The
chunker splits on those markers, and until this test existed every ``page_range``
it produced was one page higher than the marker it described: the text before the
first marker was pushed out as a page of its own, so a 124-page document was
cited as pages 2 to 125. The marker's own capture group was returned by
``re.split`` as well, so each passage also carried the bare page number as a
line of its own.

Run with: ``pytest tests/test_markitdown_plus_page_chunks.py``
(``pytest.ini`` points ``testpaths`` at ``e2e``, so a plain ``pytest`` run does
not pick this file up.)
"""

from plugins.markitdown_plus_ingest import MarkItDownPlusPlugin


def _pages(markdown: str, pages_per_chunk: int = 1):
    plugin = MarkItDownPlusPlugin()
    chunks, metadata, chunked = plugin._chunk_by_page(markdown, pages_per_chunk)
    return chunks, [entry["page_range"] for entry in metadata], chunked


TWO_PAGES = "\n<!-- Page 1 -->\n\nBlue.\n\n<!-- Page 2 -->\n\nGreen.\n"


def test_one_page_per_chunk_numbers_pages_from_the_first_marker():
    chunks, ranges, chunked = _pages(TWO_PAGES, 1)

    assert chunked is True
    assert ranges == ["1", "2"]
    assert "Blue." in chunks[0]
    assert "Green." in chunks[1]


def test_page_marker_numbers_do_not_leak_into_the_passage():
    chunks, _, _ = _pages(TWO_PAGES, 1)

    for chunk in chunks:
        body = "\n".join(line for line in chunk.splitlines() if "<!--" not in line)
        assert not any(line.strip().isdigit() for line in body.splitlines()), chunk


def test_two_pages_per_chunk_makes_one_chunk_for_two_pages():
    chunks, ranges, _ = _pages(TWO_PAGES, 2)

    assert ranges == ["1-2"]
    assert len(chunks) == 1
    assert "Blue." in chunks[0]
    assert "Green." in chunks[0]


def test_uneven_final_group_keeps_its_own_range():
    markdown = "\n<!-- Page 1 -->\n\nA.\n\n<!-- Page 2 -->\n\nB.\n\n<!-- Page 3 -->\n\nC.\n"

    _, ranges, _ = _pages(markdown, 2)

    assert ranges == ["1-2", "3"]


def test_text_before_the_first_marker_stays_with_page_one():
    markdown = "Title of the document\n\n<!-- Page 1 -->\n\nBlue.\n\n<!-- Page 2 -->\n\nGreen.\n"

    chunks, ranges, _ = _pages(markdown, 1)

    assert ranges == ["1", "2"]
    assert "Title of the document" in chunks[0]
    assert "Blue." in chunks[0]


def test_slide_markers_are_counted_like_pages():
    markdown = "\n<!-- Slide 1 -->\n\nOne.\n\n<!-- Slide 2 -->\n\nTwo.\n"

    _, ranges, _ = _pages(markdown, 1)

    assert ranges == ["1", "2"]


def test_a_document_without_markers_is_not_page_chunked():
    chunks, ranges, chunked = _pages("Just some text with no page markers.\n", 1)

    assert (chunks, ranges, chunked) == ([], [], False)
