"""PDF import: physical pages, tables, figures and links, on a PDF made here."""
import io
from hashlib import sha256

import pymupdf
import pytest
from httpx import AsyncClient
from lamb.library.plugins import pdf
from lamb.library.plugins.base import SourceProblem
from lamb.library.plugins.markitdown_import import MarkItDownImportPlugin, _slides
from lamb.library.plugins.markitdown_plus_import import MarkItDownPlusPlugin

from tests.library.polling import wait_for_ready


def picture(color, side=40):
    pixels = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, side, side), False)
    pixels.set_rect(pixels.irect, color)
    return pixels.tobytes("png")


def table(page, top, rows, widths=(120, 90, 150)):
    y = top
    for row in rows:
        height = 16 * max(cell.count("\n") + 1 for cell in row) + 4
        x = 72
        for cell, width in zip(row, widths, strict=True):
            box = pymupdf.Rect(x, y, x + width, y + height)
            page.draw_rect(box)
            page.insert_textbox(box + (4, 3, 0, 0), cell, fontsize=10)
            x += width
        y += height


def lesson():
    """A field guide with one of everything a teacher's PDF has."""
    document = pymupdf.open()
    logo = picture((9, 9, 9), 30)
    for _ in range(6):
        document.new_page()
    pages = list(document)
    for page in pages:
        page.insert_image(pymupdf.Rect(500, 20, 530, 50), stream=logo)

    one = pages[0]
    one.insert_text((72, 80), "River fieldwork", fontsize=20)
    one.insert_text((72, 120), "Deliver the water samples within four hours. The labo-")
    one.insert_text((72, 134), "ratory closes at 18:00. See the safety rules first.")
    one.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(195, 124, 300, 138),
                     "uri": "https://example.org/rules_(2026)?a=1&b=2"})

    two = pages[1]
    two.insert_text((72, 80), "Table 1. Flow by station, in litres per second")
    table(two, 100, [("Station", "Flow", "Notes"), ("North | bridge", "15", "Shallow\nRocky bed"), ("Mill", "42", "")])
    two.insert_text((72, 230), "Compare both stations.")

    three = pages[2]
    three.insert_text((72, 80), "Water enters the filter from above.")
    three.insert_image(pymupdf.Rect(72, 100, 172, 200), stream=picture((200, 0, 0)))
    three.insert_text((72, 215), "Figure 1. The sand filter")
    three.insert_text((72, 260), "Clean water leaves below.")

    four = pages[3]
    four.insert_text((72, 80), "The same filter, and the pump that feeds it.")
    four.insert_image(pymupdf.Rect(72, 100, 172, 200), stream=picture((200, 0, 0)))
    four.insert_image(pymupdf.Rect(72, 220, 172, 320), stream=picture((0, 0, 200)))
    four.insert_text((72, 335), "Figure 2. The pump")

    # Page five is a photograph of a page: a picture and no text.
    pages[4].insert_image(pymupdf.Rect(60, 60, 540, 780), stream=picture((90, 90, 90), 60))

    six = pages[5]
    six.insert_text((72, 80), "Results")
    six.insert_text((72, 120), ["# not a heading", "for x in river:", "    print(x)"], fontname="cour", fontsize=10)
    six.insert_text((72, 200), "42 is a number of the text, not of the page.")
    document.set_toc([[1, "River fieldwork", 1], [2, "Results", 6]])
    return document


def saved(tmp_path, document, **options):
    path = tmp_path / "lesson.pdf"
    document.save(path, **options)
    return path


@pytest.fixture
def content(tmp_path):
    return pdf.read_pdf(saved(tmp_path, lesson()))


def test_every_physical_page_has_its_own_text(content):
    assert [page.page_number for page in content.pages] == [1, 2, 3, 4, 5, 6]
    texts = [page.text for page in content.pages]
    assert "within four hours" in texts[0] and "Compare both" in texts[1] and "42 is a number" in texts[5]
    assert content.without_text == [5]
    # Nothing is added between the pages, and nothing is lost.
    assert content.full_text.count("\n\n") >= 5 and "Page" not in content.full_text
    for text in texts:
        assert text.replace("../images/", "images/") in content.full_text


def test_headings_come_from_the_outline_and_code_stays_code(content):
    assert content.pages[0].text.startswith("# River fieldwork\n\n")
    assert content.pages[5].text.startswith("## Results\n\n")
    assert "```\n# not a heading\nfor x in river:\n    print(x)\n```" in content.pages[5].text


def test_a_cut_word_is_joined_and_links_keep_their_address(content):
    text = content.pages[0].text
    assert "The laboratory closes at 18:00." in text
    before, _, after = text.partition("](https://example.org/rules_%282026%29?a=1&b=2)")
    assert "closes at 18:00. " in before and "safety" in before.rpartition("[")[2] and after


def test_a_table_keeps_rows_columns_and_its_place(content):
    text = content.pages[1].text
    assert content.tables == 1
    assert text == (
        "Table 1. Flow by station, in litres per second\n\n"
        "| Station | Flow | Notes |\n| --- | --- | --- |\n"
        "| North \\| bridge | 15 | Shallow<br>Rocky bed |\n| Mill | 42 |  |\n\n"
        "Compare both stations.")


def test_a_printed_table_with_only_horizontal_rules(tmp_path):
    document = pymupdf.open()
    page = document.new_page()
    for y in (100, 122, 190):
        page.draw_line((72, y), (400, y))
    rows = [(115, "Language", "Rank", "Speakers"), (140, "Catalan", "", "9 M"), (160, "Spanish, as a", "4", "559 M"),
            (172, "", "", "(2024)")]
    for y, *cells in rows:
        for x, cell in zip((76, 200, 300), cells, strict=True):
            page.insert_text((x, y), cell)
    assert pdf.read_pdf(saved(tmp_path, document)).full_text == (
        "| Language | Rank | Speakers |\n| --- | --- | --- |\n| Catalan |  | 9 M |\n"
        "| Spanish, as a | 4 | 559 M<br>(2024) |")


def test_a_grid_that_would_cut_words_stays_as_text(tmp_path):
    document = pymupdf.open()
    page = document.new_page()
    table(page, 100, [("", "", ""), ("", "", "")], widths=(40, 40, 40))
    page.insert_text((76, 115), "Everything here crosses the lines")
    page.insert_text((76, 135), "and the second row does it too")
    content = pdf.read_pdf(saved(tmp_path, document))
    assert content.tables == 0
    assert "Everything here crosses the lines" in content.full_text


def test_a_title_is_parted_from_the_text_under_it(tmp_path):
    document = pymupdf.open()
    page = document.new_page()
    page.insert_htmlbox(pymupdf.Rect(72, 72, 400, 300), "<p><b>3.2 The pump</b><br>It moves <b>clean</b> water.</p>")
    assert pdf.read_pdf(saved(tmp_path, document)).full_text == "3.2 The pump\n\nIt moves clean water."


def test_each_figure_is_stored_once_and_shown_where_it_was(content):
    # The filter appears on two pages. The logo on every page is left out.
    assert [(image.page_number, image.description) for image in content.images] == [
        (3, "Figure 1. The sand filter"), (4, "Figure 2. The pump"), (5, None)]
    assert len({sha256(image.data).digest() for image in content.images}) == 3
    third, fourth = content.pages[2].text, content.pages[3].text
    assert third == ("Water enters the filter from above.\n\n![Figure 1. The sand filter](../images/img_001.png)\n\n"
                     "Figure 1. The sand filter\n\nClean water leaves below.")
    assert "../images/img_001.png" in fourth and "../images/img_002.png" in fourth
    assert "](images/img_002.png)" in content.full_text


def test_a_figure_with_transparency_or_an_unusual_format_becomes_png(tmp_path):
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 60), "Two drawings")
    clear = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 30), True)
    clear.set_rect(clear.irect, (0, 0, 0, 0))
    clear.set_rect(pymupdf.IRect(0, 0, 10, 30), (0, 0, 0, 255))
    page.insert_image(pymupdf.Rect(72, 80, 172, 180), stream=clear.tobytes("png"))
    ink = pymupdf.Pixmap(pymupdf.csCMYK, pymupdf.IRect(0, 0, 30, 30), False)
    ink.set_rect(ink.irect, (0, 200, 0, 20))
    page.insert_image(pymupdf.Rect(72, 200, 172, 300), stream=ink.tobytes("jpeg"))
    images = pdf.read_pdf(saved(tmp_path, document)).images
    assert [image.data[:4] for image in images] == [b"\x89PNG"] * 2
    # On white, as on the page. A model sees a transparent background as black.
    drawn = pymupdf.Pixmap(images[0].data)
    assert not drawn.alpha and (drawn.pixel(2, 15), drawn.pixel(25, 15)) == ((0, 0, 0), (255, 255, 255))


def test_two_columns_are_read_one_after_the_other(tmp_path):
    document = pymupdf.open()
    page = document.new_page()
    for x, name in ((60, "left"), (320, "right")):
        page.insert_textbox(pymupdf.Rect(x, 80, x + 200, 400), "\n\n".join(f"{name} {n}" for n in range(3)))
    text = pdf.read_pdf(saved(tmp_path, document)).full_text
    assert text.index("left 2") < text.index("right 0")


def test_a_large_document_keeps_its_page_numbers(tmp_path):
    document = pymupdf.open()
    for number in range(1, 125):
        document.new_page().insert_text((72, 72), f"Marker {number}.")
    pages = pdf.read_pdf(saved(tmp_path, document)).pages
    assert [page.text for page in pages] == [f"Marker {page.page_number}." for page in pages] and len(pages) == 124


@pytest.mark.parametrize("plugin", [MarkItDownImportPlugin, MarkItDownPlusPlugin])
def test_both_document_plugins_read_a_pdf_alike(tmp_path, plugin):
    result = plugin().import_content(str(saved(tmp_path, lesson())))
    assert (len(result.pages), len(result.images)) == (6, 3)
    details = {name: result.metadata[name] for name in ("page_count", "image_count", "table_count", "pages_without_text")}
    assert details == {"page_count": 6, "image_count": 3, "table_count": 1, "pages_without_text": [5]}
    assert result.images[0].description == "Figure 1. The sand filter"


def test_slides_use_the_numbers_of_the_presentation():
    slides = _slides("\n\n<!-- Slide number: 1 -->\nBlue\n\n---\n\nsky\n<!-- Slide number: 2 -->\nGreen 3\n")
    assert [(slide.page_number, slide.text) for slide in slides] == [(1, "Blue\n\n---\n\nsky"), (2, "Green 3")]


def broken(kind):
    document = pymupdf.open()
    page = document.new_page()
    if kind == "damaged":
        return b"%PDF-1.7 and then nothing"
    if kind == "no_text":
        page.insert_image(page.rect, stream=picture((1, 2, 3)))
        return document.tobytes()
    page.insert_text((72, 72), "Secret")
    return document.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b")


@pytest.mark.parametrize("kind", ["damaged", "no_text", "password"])
def test_an_unreadable_pdf_names_its_problem(tmp_path, kind):
    path = tmp_path / "x.pdf"
    path.write_bytes(broken(kind))
    with pytest.raises(SourceProblem) as raised:
        pdf.read_pdf(path)
    assert raised.value.code == kind


@pytest.mark.asyncio
async def test_a_teacher_imports_an_illustrated_pdf(client: AsyncClient, library: dict):
    base = f"/libraries/{library['id']}"
    response = await client.post(f"{base}/import/file", data={"plugin_name": "markitdown_import", "title": "Guide"},
                                 files={"file": ("guide.pdf", io.BytesIO(lesson().tobytes()), "application/pdf")})
    assert response.status_code == 202, response.text
    item = f"{base}/items/{response.json()['item_id']}"
    assert await wait_for_ready(client, library["id"], response.json()["item_id"]) == "ready"
    detail = (await client.get(item)).json()
    assert (detail["page_count"], detail["image_count"]) == (6, 3)
    assert detail["metadata"]["pages_without_text"] == [5]
    assert len(detail["metadata"]["permalinks"]["pages"]) == 6
    page = await client.get(f"{item}/content/pages/page_002")
    assert "| Mill | 42 |" in page.text


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["damaged", "no_text", "password"])
async def test_a_teacher_learns_why_a_pdf_failed(client: AsyncClient, library: dict, kind: str):
    response = await client.post(
        f"/libraries/{library['id']}/import/file", data={"plugin_name": "markitdown_import", "title": kind},
        files={"file": (f"{kind}.pdf", io.BytesIO(broken(kind)), "application/pdf")})
    item = response.json()["item_id"]
    assert await wait_for_ready(client, library["id"], item) == "failed"
    status = (await client.get(f"/libraries/{library['id']}/items/{item}/status")).json()
    assert status["processing_stats"] == {"problem": kind} and status["problem"] == kind
    listed = (await client.get(f"/libraries/{library['id']}/items")).json()["items"]
    assert [entry["problem"] for entry in listed] == [kind]
    assert status["error_message"] == str(SourceProblem(kind))


@pytest.mark.parametrize("lead", [12, 16])
def test_the_note_right_under_a_table_stays(tmp_path, lead):
    document = pymupdf.open()
    page = document.new_page()
    for line in range(5):
        page.draw_line((72, 100 + line * lead), (400, 100 + line * lead))
    for x in (72, 200, 400):
        page.draw_line((x, 100), (x, 100 + 4 * lead))
    for line, cells in enumerate([("Station", "Flow"), ("North", "15"), ("Mill", "42"), ("Lake", "7")], 1):
        for x, cell in zip((76, 204), cells, strict=True):
            page.insert_text((x, 97 + line * lead), cell)
    page.insert_text((76, 97 + 5 * lead), "Lake was dry in August")
    assert len(page.get_text("blocks")) == 1  # The file gives the table and its note as one block.
    content = pdf.read_pdf(saved(tmp_path, document))
    assert content.tables == 1
    assert content.full_text == ("| Station | Flow |\n| --- | --- |\n| North | 15 |\n| Mill | 42 |\n| Lake | 7 |\n\n"
                                 "Lake was dry in August")


def test_a_footer_on_every_page_is_kept_once(tmp_path):
    document = pymupdf.open()
    for number in range(1, 7):
        page = document.new_page()
        page.insert_text((72, 40), "River fieldwork" if number % 2 else "Safety rules", fontsize=9)
        page.insert_text((72, 60), f"Exercise {number}")
        page.insert_text((72, 300), f"Station {number} is upstream.")
        page.insert_text((72, 400), "Wear a helmet.")  # Repeated, but part of the lesson.
        page.insert_text((72, 780), "Free to share with credit.", fontsize=8)
        page.insert_text((500, 810), f"{number} / 6", fontsize=8)
    pages = [page.text for page in pdf.read_pdf(_file(tmp_path, document)).pages]
    whole = "\n".join(pages)
    assert whole.count("Free to share with credit.") == whole.count(" / 6") == 1
    # Three pages are too few to tell a header from a title.
    assert whole.count("River fieldwork") == whole.count("Safety rules") == 3
    assert whole.count("Wear a helmet.") == 6
    assert pages[3] == "Safety rules\n\nExercise 4\n\nStation 4 is upstream.\n\nWear a helmet."


def test_a_chapter_title_stays_when_it_repeats_in_the_margin(tmp_path):
    document = pymupdf.open()
    for number in range(1, 7):
        document.new_page().insert_text((72, 60), "Exercises")
        document[-1].insert_text((72, 300), f"Task {number}")
    document.set_toc([[1, "Exercises", number] for number in range(1, 7)])
    pages = pdf.read_pdf(_file(tmp_path, document)).pages
    assert [page.text for page in pages] == [f"# Exercises\n\nTask {number}" for number in range(1, 7)]


@pytest.mark.parametrize("answers", [
    ("Answer: 12", "Answer: 27", "Answer: 39", "Answer: 51"), ("12", "27", "39", "51"),
    ("Figure 1. A net", "Figure 2. A net", "Figure 3. A net", "Figure 4. A net"),
    ("x = +2", "x = -2", "x = 2", "x = 3"), ("$ 1", "$ 2", "$ 3", "$ 4")])
def test_different_texts_at_the_foot_all_stay(tmp_path, answers):
    document = pymupdf.open()
    for number, answer in enumerate(answers, 1):
        page = document.new_page()
        page.insert_text((72, 300), f"Question {number}.")
        page.insert_text((72, 770), answer)
        page.insert_text((72, 800), "Free to share with credit.", fontsize=8)
        page.insert_text((500, 825), f"Page {number + 8} of 40", fontsize=8)
    pages = [page.text for page in pdf.read_pdf(_file(tmp_path, document)).pages]
    first = f"Question 1.\n\n{answers[0]}\n\nFree to share with credit.\n\nPage 9 of 40"
    assert pages == [first, *(f"Question {n}.\n\n{answer}" for n, answer in enumerate(answers[1:], 2))]


@pytest.mark.parametrize("counter", ["{}", "- {} -", "{} / 6", "pàg. {}", "Página {} de 6", "{}. orrialdea"])
def test_page_counters_in_several_forms(tmp_path, counter):
    document = pymupdf.open()
    for number in range(1, 7):
        document.new_page().insert_text((72, 300), "Water.")
        document[-1].insert_text((300, 810), counter.format(number))
    pages = [page.text for page in pdf.read_pdf(_file(tmp_path, document)).pages]
    assert pages == [f"Water.\n\n{counter.format(1)}", *["Water."] * 5]


def _file(tmp_path, document):
    path = tmp_path / "repeated.pdf"
    document.save(path)
    return path
