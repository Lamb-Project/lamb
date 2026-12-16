"""Local regression tests; no KB server, models or API credentials required."""

import random

import pytest

from plugins.markitdown_plus_ingest import MarkItDownPlusPlugin


def test_sections_preserve_preamble_and_repeated_parent_branches():
    source = """Preamble.
# Repeated
Intro first.
## Method
First result.
# Middle
Middle result.
![Middle figure](figure.png)
# Repeated
Intro last.
## Method
Last result.
"""
    chunks, metadata, success = MarkItDownPlusPlugin()._chunk_by_section(source, 2, 3)
    assert success
    assert [item["section_titles"] for item in metadata if item.get("section_titles")] == [
        ["## Method"], ["## Method"]
    ]
    text = "\n".join(chunks)
    markers = [
        "Preamble.", "Intro first.", "First result.", "Middle result.",
        "![Middle figure](figure.png)", "Intro last.", "Last result."
    ]
    positions = [text.index(marker) for marker in markers]
    assert positions == sorted(positions)
    assert all(text.count(marker) == 1 for marker in markers)


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_headings_inside_fenced_code_do_not_drive_section_layout(fence):
    source = f"Lead.\n{fence}markdown\n## Example only\n{fence}\nAfter."
    assert MarkItDownPlusPlugin()._chunk_by_section(source) == ([], [], False)


def test_long_sections_keep_context_and_page_identity():
    lead = " ".join(f"first{i}" for i in range(70))
    tail = " ".join(f"last{i}" for i in range(60))
    source = f"<!-- Page 1 -->\n# Report\n## Section\n{lead}\n<!-- Page 2 -->\n{tail}\n![Figure](figure.png)"
    chunks, metadata, success = MarkItDownPlusPlugin()._chunk_by_section(
        source, max_chars=120
    )
    assert success
    assert max(map(len, chunks)) <= 120
    assert all("## Section" in chunk for chunk in chunks if "first" in chunk or "last" in chunk)
    assert {item["page_range"] for item in metadata} == {"1", "2"}
    text = " ".join(" ".join(chunks).split())
    assert "![Figure](figure.png)" in text
    words = text.split()
    assert [word for word in words if word.startswith("first")] == lead.split()
    assert [word for word in words if word.startswith("last")] == tail.split()


def test_ingest_html_preserves_unselected_branch_table_and_figure(tmp_path):
    source = tmp_path / "document.html"
    source.write_text(
        '<p>Opening prose</p><h1>Part A</h1><p>First introduction</p>'
        '<h2>Method</h2><p>Method details</p><h1>Part B</h1>'
        '<table><tr><th>Item</th><th>Total</th></tr><tr><td>Oranges</td>'
        '<td>23</td></tr></table><p>Figure caption</p>'
        '<img alt="Plot" src="figure.png"><h1>Part C</h1><p>Last introduction</p>'
        '<h2>Findings</h2><p>Final details</p>', encoding="utf-8"
    )
    results = MarkItDownPlusPlugin().ingest(str(source), chunking_mode="by_section")
    text = "\n".join(chunk["text"] for chunk in results)
    markers = [
        "Opening prose", "First introduction", "Method details", "Oranges",
        "23", "Figure caption", "![Plot](figure.png)", "Last introduction",
        "Final details"
    ]
    positions = [text.index(marker) for marker in markers]
    assert positions == sorted(positions)
    assert results[0]["metadata"]["chunking_strategy"] == "by_section"


def test_pdf_without_structural_headings_uses_page_aware_fallback(tmp_path, monkeypatch):
    fitz = pytest.importorskip("fitz")
    source = tmp_path / "paper.pdf"
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((48, 60), "## An example, not verified structure")
        page.insert_text((48, 86), "First page prose")
        page2 = doc.new_page()
        page2.insert_text((48, 60), "Second page prose")
        page2.insert_text((48, 86), "Figure caption on page two")
        pixels = random.Random(8).randbytes(40 * 40 * 3)
        image = fitz.Pixmap(fitz.csRGB, 40, 40, pixels, False).tobytes("png")
        page2.insert_image(fitz.Rect(48, 102, 88, 142), stream=image)
        doc.save(source)

    def local_image_dir(_file, _owner, _collection):
        return tmp_path, "/fixture"

    plugin = MarkItDownPlusPlugin()
    monkeypatch.setattr(plugin, "_create_images_directory", local_image_dir)
    results = plugin.ingest(
        str(source), chunking_mode="by_section", collection_owner="test",
        collection_name="fixture", image_descriptions="basic"
    )
    assert [result["metadata"]["page_range"] for result in results] == ["1", "2"]
    assert all(result["metadata"]["chunking_fallback"] for result in results)
    assert "First page prose" in results[0]["text"]
    assert "Second page prose" in results[1]["text"]
    assert "Figure caption on page two" in results[1]["text"]
    assert "![Image from page 2](/fixture/page2_img1.png)" in results[1]["text"]
    assert (tmp_path / "page2_img1.png").stat().st_size > 1000


def test_groups_only_adjacent_sibling_sections_and_keeps_subheadings():
    source = """# Parent
## First
Before.
### Detail
Detail body.
## Second
After.
# Other
## Third
Third body.
"""
    chunks, metadata, success = MarkItDownPlusPlugin()._chunk_by_section(source, 2, 2)
    assert success
    groups = [(chunk, item["section_titles"]) for chunk, item in zip(chunks, metadata)
              if item.get("section_titles")]
    assert [titles for _, titles in groups] == [["## First", "## Second"], ["## Third"]]
    assert "### Detail\nDetail body." in groups[0][0]


def test_unstructured_html_falls_back_with_a_reason(tmp_path):
    source = tmp_path / "plain.html"
    source.write_text("<p>Introduction before structure</p><p>Body after it</p>", encoding="utf-8")
    results = MarkItDownPlusPlugin().ingest(str(source), chunking_mode="by_section")
    assert len(results) == 1
    assert "Introduction before structure" in results[0]["text"]
    assert "Body after it" in results[0]["text"]
    assert results[0]["metadata"]["chunking_strategy"].startswith("standard_")
    assert results[0]["metadata"]["chunking_fallback"] == "No structural H2 headings found"

def test_long_import_can_be_indexed_without_dropping_late_text_or_figures(tmp_path):
    chromadb = pytest.importorskip("chromadb")
    from chromadb.config import Settings

    source = tmp_path / "index.html"
    needle = "singular coral window"
    source.write_text(
        "<p>Opening words.</p><h1>Parent</h1><h2>Known heading</h2><p>"
        + "word " * 400 + needle + ".</p><h1>Unmatched branch</h1>"
        "<p>Middle unselected.</p><img src='photo.png' alt='figure'>",
        encoding="utf-8",
    )
    results = MarkItDownPlusPlugin().ingest(str(source), chunking_mode="by_section", chunk_size=120)
    client = chromadb.PersistentClient(path=str(tmp_path / "index"), settings=Settings(anonymized_telemetry=False))
    collection = client.create_collection("section_fixture", embedding_function=None)
    documents = [result["text"] for result in results]
    collection.add(
        ids=[str(i) for i in range(len(results))],
        documents=documents,
        metadatas=[result["metadata"] for result in results],
        embeddings=[[float(needle in document), 1.0] for document in documents],
    )
    retrieved = collection.query(query_embeddings=[[1.0, 1.0]], n_results=1)["documents"][0][0]
    assert "## Known heading" in retrieved
    assert needle in retrieved
    assert collection.get(where_document={"$contains": "![figure](photo.png)"})["ids"]
