"""Read a PDF into Markdown, one text per physical page, with its tables, figures and links.

Every import plugin that accepts PDFs uses this. No text or figure leaves LAMB here.
"""

import re
import textwrap
from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
from itertools import groupby
from pathlib import Path

from lamb.library.plugins.base import ExtractedImage, PageContent, SourceProblem

# Formats that every browser shows. Anything else is stored as PNG.
_WEB_IMAGES = {"png", "jpeg", "jpg"}
_MAX_PIXELS = 50_000_000
_MIN_SIDE = 24  # points. Smaller pictures are icons and bullets.
_MARGIN = 0.12  # Share of the page, at the top and at the bottom, where headers and footers are.
_MONOSPACED = 8  # PyMuPDF's flag of a fixed-width font
_BOLD = 16
_CAPTION = re.compile(r"(?:fig(?:ure|ura)?|image|imagen|imatge|irudia|diagram)\b", re.IGNORECASE)
# "8 / 124", "8", "- 8 -", "Page 8 of 124", "pàg. 8", "8. orrialdea"
_COUNTER = re.compile(r"(?:(?:page|p[aáà]g(?:ina)?|p|pp)\b\.?\s*)?[-–—]?\s*(\d{1,4})\s*(?:(?:/|of|de)\s*(\d{1,4}))?\s*"
                      r"(?:[-–—]|\.?\s*orri(?:a|aldea)?)?", re.IGNORECASE)
_BULLET = re.compile(r"^[•◦▪‣●○∙·–]\s*")


@dataclass
class PDFContent:
    pages: list[PageContent] = field(default_factory=list)
    images: list[ExtractedImage] = field(default_factory=list)
    without_text: list[int] = field(default_factory=list)
    tables: int = 0

    @property
    def full_text(self) -> str:
        """The whole document. Its links to figures are relative to the folder of full.md."""
        return "\n\n".join(page.text.replace("](../images/", "](images/") for page in self.pages if page.text)


def read_pdf(path: Path) -> PDFContent:
    import pymupdf  # noqa: PLC0415

    try:
        document = pymupdf.open(str(path), filetype="pdf")
    except Exception as exc:
        raise SourceProblem("damaged") from exc
    with document:
        if document.needs_pass:
            raise SourceProblem("password")
        if not len(document):
            raise SourceProblem("damaged")
        result = PDFContent()
        figures = _Figures(document)
        headings = _outline(document)
        repeated, shown = _repeated(document), set()
        for number, page in enumerate(document, 1):
            text, readable = _page(page, headings.get(number, {}), figures, result, repeated, shown)
            result.pages.append(PageContent(page_number=number, text=text))
            if not readable:
                result.without_text.append(number)
        result.images = figures.images
    if len(result.without_text) == len(result.pages):
        raise SourceProblem("no_text")
    return result


def _plain(text: str) -> str:
    return re.sub(r"\W+", "", text).casefold()


def _outline(document) -> dict[int, dict[str, int]]:
    """Headings come from the PDF's own outline. Font sizes are only a guess."""
    found: dict[int, dict[str, int]] = {}
    for level, title, number in document.get_toc(simple=True):
        if _plain(title):
            found.setdefault(number, {})[_plain(title)] = min(level, 6)
    return found


def _margin(page, box, text) -> tuple | None:
    """A text in the margin of a page, or the counter of the page: what it says and where.

    Everything but the counter is compared as it is. "Answer: 12" and "Answer: 27" are two texts.
    """
    if box[3] > page.rect.height * _MARGIN and box[1] < page.rect.height * (1 - _MARGIN):
        return None
    words = " ".join(text.split())
    counter = _COUNTER.fullmatch(words)
    if counter:
        # The number has to follow the pages. A lone 12, 27 and 39 can be answers.
        words = ("page", int(counter[1]) - page.number, counter[2])
    return (words, round(box[1] / 4)) if words else None


def _repeated(document) -> set[tuple]:
    """Headers and footers. A licence under every page would be found for any question."""
    import pymupdf  # noqa: PLC0415

    flags = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
    pages = Counter(
        entry for page in document
        for entry in {_margin(page, block[:4], block[4]) for block in page.get_text("blocks", flags=flags)
                      if block[6] == 0}
    )
    # Left and right pages can have their own header.
    return {entry for entry, count in pages.items() if entry and count > 3 and count > len(document) / 3}


class _Figures:
    """Store each picture once, however many pages show it."""

    def __init__(self, document):
        self.document = document
        self.images: list[ExtractedImage] = []
        self.names: dict[int, str | None] = {}
        self.digests: dict[str, str] = {}
        shown = Counter(xref for page in document for xref in {info[0] for info in page.get_images(full=True)})
        # A logo in every header says nothing about any page.
        self.decoration = {xref for xref, pages in shown.items() if pages > 3 and pages > len(document) / 2}

    def name(self, xref: int, page: int, caption: str | None) -> str | None:
        if xref in self.decoration:
            return None
        if xref not in self.names:
            self.names[xref] = self._store(xref, page, caption)
        return self.names[xref]

    def _store(self, xref: int, page: int, caption: str | None) -> str | None:
        import pymupdf  # noqa: PLC0415

        try:
            info = self.document.extract_image(xref)
            if not info or info["width"] * info["height"] > _MAX_PIXELS:
                return None
            data, kind = info["image"], info["ext"]
            if info.get("smask") or kind not in _WEB_IMAGES or info.get("colorspace", 3) > 3:
                pixels = pymupdf.Pixmap(self.document, xref)
                if pixels.colorspace is None or pixels.n - pixels.alpha > 3:
                    pixels = pymupdf.Pixmap(pymupdf.csRGB, pixels)
                data, kind = pixels.tobytes("png"), "png"
                if info.get("smask"):
                    data = _on_white(data, pymupdf.Pixmap(self.document, info["smask"]).tobytes("png"))
        except Exception:
            return None  # One broken picture does not lose the page.
        digest = sha256(data).hexdigest()
        if digest not in self.digests:
            name = f"img_{len(self.images) + 1:03d}.{'jpg' if kind == 'jpeg' else kind}"
            self.images.append(ExtractedImage(filename=name, data=data, page_number=page, description=caption))
            self.digests[digest] = name
        return self.digests[digest]


def _on_white(picture: bytes, mask: bytes) -> bytes:
    """As the page shows it. Black lines on a transparent background are a black square for a model."""
    from PIL import Image  # noqa: PLC0415

    drawn, seen = Image.open(BytesIO(picture)).convert("RGB"), Image.open(BytesIO(mask)).convert("L")
    if seen.size != drawn.size:
        seen = seen.resize(drawn.size)
    flat = BytesIO()
    Image.composite(drawn, Image.new("RGB", drawn.size, "white"), seen).save(flat, "PNG")
    return flat.getvalue()


def _page(page, headings, figures, result, repeated, shown) -> tuple[str, bool]:
    import pymupdf  # noqa: PLC0415

    flags = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
    links = [(pymupdf.Rect(link["from"]), link["uri"]) for link in page.get_links() if link.get("uri")]
    found = [block for block in page.get_text("rawdict" if links else "dict", flags=flags)["blocks"]
             if block["type"] == 0]
    if links:
        # A link can cover part of a run of text, so there each letter needs its position.
        for span in (span for block in found for line in block["lines"] for span in line["spans"]):
            span["text"] = "".join(letter["c"] for letter in span["chars"])
    blocks = [
        (pymupdf.Rect(block["bbox"]), block["lines"]) for block in found
        if any(span["text"].strip() for line in block["lines"] for span in line["spans"])
    ]
    blocks = [block for block in blocks if not _again(page, block, headings, repeated, shown)]
    tables = _tables(page)
    result.tables += len(tables)

    parts: list[tuple[pymupdf.Rect, str]] = []
    written = set()
    for box, lines in blocks:
        pieces = _apart(lines, tables)
        for table, piece in pieces:
            if table is None:
                place = box if len(pieces) == 1 else _around(piece)
                parts += [(place, text) for run in _runs(piece) if (text := _paragraph(run, links, headings))]
            elif table not in written:
                written.add(table)
                parts.append(tables[table])
    readable = bool(parts)

    for info in sorted(page.get_image_info(xrefs=True), key=lambda info: (info["bbox"][1], info["bbox"][0])):
        box = pymupdf.Rect(info["bbox"]) & page.rect
        if not info["xref"] or box.is_empty or min(box.width, box.height) < _MIN_SIDE:
            continue
        caption = _caption(box, parts)
        name = figures.name(info["xref"], page.number + 1, caption)
        if name:
            alternative = textwrap.shorten(re.sub(r"[\[\]\\]", "", caption or ""), 120, placeholder="…")
            parts.insert(_place(box, parts), (box, f"![{alternative}](../images/{name})"))
    return "\n\n".join(text for _, text in parts), readable


def _again(page, block, headings, repeated, shown) -> bool:
    """A header or footer that an earlier page already gave. The document keeps the first one."""
    box, lines = block
    text = "\n".join("".join(span["text"] for span in line["spans"]) for line in lines)
    entry = _margin(page, box, text)
    if entry not in repeated or _plain(text) in headings:
        return False
    if entry in shown:
        return True
    shown.add(entry)
    return False


def _inside(box, area) -> bool:
    return area.contains((box.tl + box.br) / 2)


def _around(pieces):
    import pymupdf  # noqa: PLC0415

    box = pymupdf.Rect(pieces[0]["bbox"])
    for piece in pieces[1:]:
        box |= pymupdf.Rect(piece["bbox"])
    return box


def _apart(lines, tables) -> list[tuple[int | None, list]]:
    """Part a block where a table begins or ends. The file can hold a table and the note under it as one."""
    import pymupdf  # noqa: PLC0415

    def table_of(span):
        box = pymupdf.Rect(span["bbox"])
        return next((index for index, (area, _) in enumerate(tables) if _inside(box, area)), None)

    parts: list[tuple[int | None, list]] = []
    for line in lines:
        groups = [(table, list(spans)) for table, spans in groupby(line["spans"], key=table_of)]
        for table, spans in groups:
            piece = line if len(groups) == 1 else {**line, "spans": spans, "bbox": tuple(_around(spans))}
            if parts and parts[-1][0] == table:
                parts[-1][1].append(piece)
            else:
                parts.append((table, [piece]))
    return parts


def _tables(page) -> list:
    """Tables with their cells. One that would cut or lose a word stays as plain text instead."""
    import pymupdf  # noqa: PLC0415

    words = page.get_text("words", flags=pymupdf.TEXT_MEDIABOX_CLIP)
    try:
        grids = [(pymupdf.Rect(table.bbox), table.extract()) for table in page.find_tables().tables]
    except Exception:
        grids = []
    found = []
    for area, cells in grids:
        text = _grid(cells, [word[4] for word in words if _inside(pymupdf.Rect(word[:4]), area)])
        if text:
            found.append((area, text))
    for area in _ruled(page):
        if any(area.intersects(other) for other, _ in found):
            continue
        inside = [word for word in words if _inside(pymupdf.Rect(word[:4]), area)]
        text = _grid(_columns(inside), [word[4] for word in inside])
        if text:
            found.append((area, text))
    return found


def _grid(cells, words) -> str | None:
    rows = [[_cell(cell) for cell in row] for row in cells]
    rows = [row for row in rows if any(row)]
    columns = [index for index in range(len(rows[0]) if rows else 0) if any(row[index] for row in rows)]
    # A frame around a paragraph is not a table.
    if len(rows) < 2 or len(columns) < 2:
        return None
    kept = Counter(word for row in cells for cell in row for word in (cell or "").split())
    if Counter(words) - kept:
        return None
    lines = ["| " + " | ".join(row[index] for index in columns) + " |" for row in rows]
    lines.insert(1, "|" + " --- |" * len(columns))
    return "\n".join(lines)


def _ruled(page) -> list:
    """Areas between horizontal rules of the same width, as printed tables have them."""
    import pymupdf  # noqa: PLC0415

    rules: dict[tuple[int, int], list[float]] = {}
    for drawing in page.get_drawings():
        box = drawing["rect"]
        if box.height < 3 and box.width > 100:
            rules.setdefault((round(box.x0 / 4), round(box.x1 / 4)), []).append(box.y0)
    # Three rules: above the header, below it and at the end.
    return [pymupdf.Rect(left * 4 - 4, min(tops), right * 4 + 4, max(tops))
            for (left, right), tops in rules.items() if len({round(top) for top in tops}) >= 3]


def _columns(words) -> list[list[str]]:
    """Columns are the vertical gaps that no word crosses. A row starts where the first column does."""
    if not words:
        return []
    edges, reach = [], None
    for x0, x1 in sorted((word[0], word[2]) for word in words):
        if reach is None or x0 - reach > 5:
            edges.append(x0)
        reach = max(reach or x1, x1)
    height = sorted(word[3] - word[1] for word in words)[len(words) // 2]
    lines: list[tuple[float, list]] = []
    for word in sorted(words, key=lambda word: ((word[1] + word[3]) / 2, word[0])):
        middle = (word[1] + word[3]) / 2
        if not lines or middle - lines[-1][0] > height / 2:
            lines.append((middle, []))
        lines[-1][1].append(word)
    rows: list[list[str]] = []
    before = None
    for middle, line in lines:
        cells = [""] * len(edges)
        for word in sorted(line):
            column = max(index for index, edge in enumerate(edges) if word[0] >= edge)
            cells[column] += (" " if cells[column] else "") + word[4]
        if rows and not cells[0] and middle - before < height * 1.6:
            rows[-1] = ["\n".join(filter(None, pair)) for pair in zip(rows[-1], cells, strict=True)]
        else:
            rows.append(cells)
        before = middle
    return rows


def _cell(text) -> str:
    return "<br>".join(line.strip().replace("|", "\\|") for line in (text or "").splitlines() if line.strip())


def _runs(lines) -> list[list]:
    """Part a title from the text under it when the file holds both as one block."""
    def style(line):
        spans = [span for span in line["spans"] if span["text"].strip()]
        return (round(max(span["size"] for span in spans)), all(span["flags"] & _BOLD for span in spans),
                all(span["flags"] & _MONOSPACED for span in spans))

    runs: list[list] = []
    last = None
    for line in lines:
        if not any(span["text"].strip() for span in line["spans"]):
            continue
        # Pieces of one printed line belong together, whatever their style.
        same_line = bool(runs) and abs(runs[-1][-1]["bbox"][3] - line["bbox"][3]) < 3
        now = style(line)
        if runs and (same_line or now == last):
            runs[-1].append(line)
        else:
            runs.append([line])
        last = last if same_line else now
    return runs


def _paragraph(lines, links, headings) -> str:
    spans = [span for line in lines for span in line["spans"] if span["text"].strip()]
    raw = ["".join(span["text"] for span in line["spans"]) for line in lines]
    level = headings.get(_plain("".join(raw)))
    if level:
        return "#" * level + " " + " ".join(" ".join(raw).split())
    if all(span["flags"] & _MONOSPACED for span in spans) and len(lines) > 1:
        return "```\n" + "\n".join(_code(lines, raw)) + "\n```"
    text = ""
    for line in lines:
        piece = _line(line, links)
        if not piece:
            continue
        if _BULLET.match(piece):
            text += ("\n" if text else "") + "- " + _BULLET.sub("", piece)
        elif re.search(r"\w-$", text) and piece[0].islower():
            text = text[:-1] + piece  # A word that the page cut in two.
        else:
            text += (" " if text else "") + piece
    # Text of the document that Markdown would take for structure.
    return re.sub(r"^(#{1,6}\s|>|```)", r"\\\1", text, flags=re.MULTILINE)


def _code(lines, raw):
    """Keep the lines and the indentation, which is a position in the page."""
    left = min(line["bbox"][0] for line in lines)
    rows: list[tuple[float, str]] = []
    for line, text in zip(lines, raw, strict=True):
        width = max((line["bbox"][2] - line["bbox"][0]) / max(len(text), 1), 1)
        column = round((line["bbox"][0] - left) / width)
        if rows and abs(rows[-1][0] - line["bbox"][1]) < 2:
            rows[-1] = (rows[-1][0], rows[-1][1].ljust(column) + text)
        else:
            rows.append((line["bbox"][1], " " * column + text))
    return [text.rstrip() for _, text in rows]


def _line(line, links) -> str:
    text, address = "", None
    pieces = [(piece["c"], piece["bbox"]) if "c" in piece else (piece["text"], piece["bbox"])
              for span in line["spans"] for piece in span.get("chars", [span])]
    for piece, box in pieces:
        middle = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        target = next((uri for area, uri in links if area.contains(middle)), None)
        if target != address:
            text = _close(text, address)
            if target:
                text += "["
            address = target
        text += piece.replace("[", "\\[").replace("]", "\\]") if target else piece
    return " ".join(_close(text, address).split())


def _close(text: str, address: str | None) -> str:
    if not address:
        return text
    if text.endswith("["):
        return text[:-1]
    safe = address.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
    return text.rstrip() + f"]({safe})" + (" " if text.endswith(" ") else "")


def _caption(box, parts) -> str | None:
    """The words that the document itself puts under or over the figure."""
    near = [
        (abs(area.y0 - box.y1), text) if area.y0 >= box.y1 - 4 else (abs(box.y0 - area.y1) + 1, text)
        for area, text in parts
        if area.x0 < box.x1 and area.x1 > box.x0 and (area.y0 >= box.y1 - 4 or area.y1 <= box.y0 + 4)
        and _CAPTION.match(text)
    ]
    distance, text = min(near, default=(None, None))
    return text[:300] if distance is not None and distance < 40 else None


def _place(box, parts) -> int:
    """Before the first text that starts below the figure, in the figure's own column."""
    for index, (area, _) in enumerate(parts):
        if area.y0 >= box.y1 - 4 and area.x0 < box.x1 and area.x1 > box.x0:
            return index
    return len(parts)
