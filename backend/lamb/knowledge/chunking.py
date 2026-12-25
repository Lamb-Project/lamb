"""Cut the markdown of a Library document into passages.

A passage follows the document: it starts at a heading or a paragraph, knows its
headings and physical pages, and leaves no text out. Sizes are UTF-8 bytes. A
token takes at least one byte, so a passage of 1,400 bytes and its headings fit a
model that reads 2,048 tokens, in any language.
"""
import re
from dataclasses import dataclass
from os.path import commonprefix

from langchain_text_splitters import RecursiveCharacterTextSplitter

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
LINK = re.compile(r"!?\[([^\]]*)\]\([^)\s]*(?:\s+\"[^\"]*\")?\)")

CONTEXT_BYTES = 300


@dataclass
class Block:
    kind: str  # heading, table, code or text
    text: str
    page: int | None
    headings: tuple[str, ...] = ()


@dataclass
class Passage:
    text: str
    headings: tuple[str, ...] = ()
    first_page: int | None = None
    last_page: int | None = None


def size(text: str) -> int:
    return len(text.encode("utf-8"))


def _blocks(pages: list[tuple[int | None, str]]) -> list[Block]:
    """Headings, tables, code and paragraphs in reading order. A section may continue on the next page."""
    found: list[Block] = []
    trail: list[tuple[int, str]] = []
    for page, markdown in pages:
        lines: list[str] = []
        kind, fence = "text", ""

        def close():
            if any(line.strip() for line in lines):
                found.append(Block(kind, "\n".join(lines), page, tuple(name for _, name in trail)))
            lines.clear()

        for line in markdown.replace("\r\n", "\n").split("\n"):
            mark = FENCE.match(line)
            if fence:
                lines.append(line)
                if mark and mark[1].startswith(fence):
                    close()
                    fence = ""
                continue
            heading = HEADING.match(line)
            here = "code" if mark else "heading" if heading else "table" if line.lstrip().startswith("|") else "text"
            if here != kind or here in ("code", "heading") or not line.strip():
                close()
            kind = here
            if mark:
                fence = mark[1]
            if heading:
                level = len(heading[1])
                trail = [entry for entry in trail if entry[0] < level] + [(level, plain(heading[2]))]
            if line.strip():
                lines.append(line)
            if heading:
                close()
        close()
    return found


def _split(block: Block, limit: int) -> list[Block]:
    """A block longer than a passage. The rows of a table keep their header."""
    if size(block.text) <= limit:
        return [block]
    pieces: list[str] = []
    rows = block.text.split("\n")
    if block.kind == "table" and len(rows) > 2 and TABLE_RULE.match(rows[1]) and size("\n".join(rows[:2])) < limit // 2:
        header, current = rows[:2], []
        for row in rows[2:]:
            if current and size("\n".join([*header, *current, row])) > limit:
                pieces.append("\n".join([*header, *current]))
                current = []
            current.append(row)
        pieces.append("\n".join([*header, *current]))
    else:
        pieces = [block.text]
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=limit, chunk_overlap=0, length_function=size, keep_separator="end", strip_whitespace=True,
        separators=["\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " ", ""])
    texts = [part for piece in pieces for part in (splitter.split_text(piece) if size(piece) > limit else [piece])]
    return [Block(block.kind, text, block.page, block.headings) for text in texts]


def _passage(parts: list[Block]) -> Passage:
    numbers = [part.page for part in parts if part.page is not None]
    trails = [part.headings for part in parts if part.kind != "heading"] or [parts[-1].headings]
    # Short sections share a passage. Name only what they have in common.
    return Passage("\n\n".join(part.text for part in parts), tuple(commonprefix(trails)),
                   min(numbers, default=None), max(numbers, default=None))


def split(pages: list[tuple[int | None, str]], limit: int) -> list[Passage]:
    """Fill each passage up to ``limit``. A heading starts a new one unless the current one is still short.

    Headings that open a passage may add up to ``CONTEXT_BYTES`` to it.
    """
    found: list[Passage] = []
    parts: list[Block] = []

    def used() -> int:
        return sum(size(part.text) + 2 for part in parts)

    for block in (piece for whole in _blocks(pages) for piece in _split(whole, limit)):
        full = used() + size(block.text) > limit
        if parts and (full or (block.kind == "heading" and used() >= limit // 3)):
            # Headings at the end belong to what follows.
            opening = len(parts)
            while opening and parts[opening - 1].kind == "heading":
                opening -= 1
            if sum(size(part.text) + 2 for part in parts[opening:]) > CONTEXT_BYTES:
                opening = len(parts)
            if opening:
                found.append(_passage(parts[:opening]))
            parts = parts[opening:]
        parts.append(block)
    if parts:
        found.append(_passage(parts))
    return found


def plain(text: str) -> str:
    """Words without the addresses of links and pictures."""
    return LINK.sub(r"\1", text)


def _clip(text: str, limit: int) -> str:
    return text.encode("utf-8")[:limit].decode("utf-8", "ignore").strip()


def for_embedding(title: str, passage: Passage) -> str:
    """What the embedding model reads: where the passage belongs, then its words."""
    context = " > ".join(filter(None, (_clip(title, CONTEXT_BYTES // 3), *passage.headings[-3:])))
    return f"{_clip(context, CONTEXT_BYTES)}\n\n{plain(passage.text)}"
