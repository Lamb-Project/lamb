"""Business logic for content item retrieval and disk operations.

This module handles:
- Reading content from disk (for API retrieval endpoints)
- Deleting content items from disk and database
"""

import json
import logging
import re
from pathlib import Path

from sqlalchemy.orm import Session

from lamb.library.database.models import ContentItem
from lamb.library.services import file_cleanup
from lamb.library.services.item_writer import sanitize_filename
from lamb.library.settings import CONTENT_DIR

logger = logging.getLogger(__name__)

# What a teacher corrected. The converted text stays as it was, and an exported Library carries both.
CORRECTIONS = "corrections.json"
MAX_FIGURE_DESCRIPTION = 1000
FIGURE = re.compile(r"!\[([^\]]*)\]\(((?:(?:\.\./)?|/docs/[^)\s]*/content/)images/([^)\s/]+))\)")


# ---------------------------------------------------------------------------
# Reading content from disk
# ---------------------------------------------------------------------------


def get_item_base_path(
    organization_id: str, library_id: str, item_id: str
) -> Path:
    """Return the base directory for a content item.

    Args:
        organization_id: Organization ID.
        library_id: Library UUID.
        item_id: Content item UUID.

    Returns:
        Path to the item's directory.
    """
    return CONTENT_DIR / organization_id / library_id / item_id


def _safe_resolve(path: Path, expected_parent: Path) -> Path | None:
    """Resolve a path and verify it stays within the expected directory.

    Prevents path traversal via symlinks or ``..`` components.

    Args:
        path: The path to verify.
        expected_parent: The directory the path must be within.

    Returns:
        The resolved path, or ``None`` if traversal was detected.
    """
    resolved = path.resolve()
    if not resolved.is_relative_to(expected_parent.resolve()):
        logger.warning("Path traversal attempt blocked: %s", path)
        return None
    return resolved


def read_full_markdown(
    organization_id: str, library_id: str, item_id: str, *, corrected: bool = True
) -> str | None:
    """Read the full.md file for a content item.

    Args:
        organization_id: Organization ID.
        library_id: Library UUID.
        item_id: Content item UUID.

    Returns:
        Markdown text, or ``None`` if not found.
    """
    base = get_item_base_path(organization_id, library_id, item_id)
    path = _safe_resolve(base / "content" / "full.md", base)
    if path is None or not path.is_file():
        return None
    return _corrected(path.read_text(encoding="utf-8"), read_corrections(base) if corrected else {})


def read_page_markdown(
    organization_id: str, library_id: str, item_id: str, page_name: str, *, corrected: bool = True
) -> str | None:
    """Read a specific page markdown file.

    Args:
        organization_id: Organization ID.
        library_id: Library UUID.
        item_id: Content item UUID.
        page_name: Page filename (e.g. ``"page_001.md"`` or ``"page_001"``).

    Returns:
        Markdown text, or ``None`` if not found.
    """
    if not page_name.endswith(".md"):
        page_name = f"{page_name}.md"
    page_name = sanitize_filename(page_name)

    base = get_item_base_path(organization_id, library_id, item_id)
    path = _safe_resolve(base / "content" / "pages" / page_name, base)
    if path is None or not path.is_file():
        return None
    return _corrected(path.read_text(encoding="utf-8"), read_corrections(base) if corrected else {})


def read_pages(organization_id: str, library_id: str, item_id: str) -> list[tuple[int | None, str]]:
    """The whole text by page number, or as one part without a number when the format has no pages."""
    where = (organization_id, library_id, item_id)
    pages = sorted((int(re.search(r"\d+", name)[0]), read_page_markdown(*where, name) or "") for name in list_pages(*where))
    return pages or [(None, read_full_markdown(*where) or "")]


def figure_text(value: str) -> str:
    """One line that fits between the brackets of a Markdown picture."""
    return " ".join(value.replace("[", "(").replace("]", ")").split())


def read_corrections(base: Path) -> dict[str, str]:
    """The descriptions a teacher wrote, by the name of the figure. An empty one leaves the figure out."""
    path = _safe_resolve(base / CORRECTIONS, base)
    if path is None or not path.is_file():
        return {}
    try:
        figures = json.loads(path.read_text(encoding="utf-8"))["figures"]
        # The file may come from an imported ZIP.
        return {name: figure_text(value)[:MAX_FIGURE_DESCRIPTION] for name, value in figures.items()
                if isinstance(value, str)}
    except (ValueError, KeyError, TypeError, AttributeError):
        logger.warning("Unreadable corrections of the document in %s", base.name)
        return {}


def write_corrections(base: Path, figures: dict[str, str]) -> None:
    """Replace them in one step, so that a reader never finds half a file."""
    fresh = base / f".{CORRECTIONS}.new"
    fresh.write_text(json.dumps({"figures": figures}, ensure_ascii=False, indent=2), encoding="utf-8")
    fresh.replace(base / CORRECTIONS)


def _corrected(text: str, figures: dict[str, str]) -> str:
    if not figures:
        return text
    return FIGURE.sub(lambda found: f"![{figures[found[3]]}]({found[2]})" if found[3] in figures else found[0], text)


def list_figures(organization_id: str, library_id: str, item_id: str) -> list[dict]:
    """The pictures that the text shows, in reading order, each one once."""
    where = (organization_id, library_id, item_id)
    stored = set(list_images(*where))
    corrected = read_corrections(get_item_base_path(*where))
    pages = [(_number(name)[0], read_page_markdown(*where, name, corrected=False)) for name in list_pages(*where)]
    found: dict[str, dict] = {}
    for page, text in pages or [(None, read_full_markdown(*where, corrected=False))]:
        for description, _, name in FIGURE.findall(text or ""):
            original = description.strip()
            if name in stored:
                found.setdefault(name, {"name": name, "page": page, "description": corrected.get(name, original),
                                        "original": original, "corrected": name in corrected})
    return list(found.values())


def read_metadata_json(
    organization_id: str, library_id: str, item_id: str
) -> dict | None:
    """Read metadata.json for a content item.

    Args:
        organization_id: Organization ID.
        library_id: Library UUID.
        item_id: Content item UUID.

    Returns:
        Parsed JSON dict, or ``None`` if not found.
    """
    base = get_item_base_path(organization_id, library_id, item_id)
    path = _safe_resolve(base / "metadata.json", base)
    if path is None or not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def read_source_ref(
    organization_id: str, library_id: str, item_id: str
) -> dict | None:
    """Read source_ref.json for a content item.

    Args:
        organization_id: Organization ID.
        library_id: Library UUID.
        item_id: Content item UUID.

    Returns:
        Parsed JSON dict, or ``None`` if not found.
    """
    base = get_item_base_path(organization_id, library_id, item_id)
    path = _safe_resolve(base / "source_ref.json", base)
    if path is None or not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def list_pages(
    organization_id: str, library_id: str, item_id: str
) -> list[str]:
    """List available page markdown files for a content item.

    Args:
        organization_id: Organization ID.
        library_id: Library UUID.
        item_id: Content item UUID.

    Returns:
        Sorted list of page filenames.
    """
    pages_dir = (
        get_item_base_path(organization_id, library_id, item_id) / "content" / "pages"
    )
    if not pages_dir.is_dir():
        return []
    return sorted((f.name for f in pages_dir.iterdir() if f.suffix == ".md"), key=lambda name: (len(name), name))


def _number(name: str) -> tuple[int, str]:
    """The converters number the images. Compare the numbers, whatever the extension."""
    digits = re.search(r"\d+", name)
    return (int(digits[0]) if digits else 0, name)


def list_images(
    organization_id: str, library_id: str, item_id: str
) -> list[str]:
    """List available image files for a content item.

    Args:
        organization_id: Organization ID.
        library_id: Library UUID.
        item_id: Content item UUID.

    Returns:
        Sorted list of image filenames.
    """
    images_dir = (
        get_item_base_path(organization_id, library_id, item_id) / "content" / "images"
    )
    if not images_dir.is_dir():
        return []
    return sorted((f.name for f in images_dir.iterdir() if f.is_file()), key=_number)


def get_image_path(
    organization_id: str, library_id: str, item_id: str, image_name: str
) -> Path | None:
    """Get the absolute path to an image file.

    Args:
        organization_id: Organization ID.
        library_id: Library UUID.
        item_id: Content item UUID.
        image_name: Image filename.

    Returns:
        Path if file exists, ``None`` otherwise.
    """
    safe_name = sanitize_filename(image_name)
    base = get_item_base_path(organization_id, library_id, item_id)
    path = _safe_resolve(base / "content" / "images" / safe_name, base)
    if path is None or not path.is_file():
        return None
    return path


def get_original_path(
    organization_id: str, library_id: str, item_id: str, filename: str
) -> Path | None:
    """Get the absolute path to the original document file.

    Args:
        organization_id: Organization ID.
        library_id: Library UUID.
        item_id: Content item UUID.
        filename: Original document filename.

    Returns:
        Path if file exists, ``None`` otherwise.
    """
    safe_name = sanitize_filename(filename)
    base = get_item_base_path(organization_id, library_id, item_id)
    path = _safe_resolve(base / "original" / safe_name, base)
    if path is None or not path.is_file():
        return None
    return path


# ---------------------------------------------------------------------------
# Deletion
# ---------------------------------------------------------------------------


def delete_content_item(
    db: Session,
    organization_id: str | None,
    library_id: str,
    item_id: str,
) -> file_cleanup.Receipt | None:
    """Remove access and finish small items on the request's background thread."""
    return file_cleanup.remove(db, library_id, item_id, organization_id)


# ---------------------------------------------------------------------------
# DB queries for content items
# ---------------------------------------------------------------------------


def get_content_item(db: Session, item_id: str) -> ContentItem | None:
    """Fetch a content item by ID.

    Args:
        db: Database session.
        item_id: Content item UUID.

    Returns:
        ContentItem row, or ``None``.
    """
    return db.query(ContentItem).filter(ContentItem.id == item_id).first()


def list_content_items(
    db: Session,
    library_id: str,
    limit: int = 20,
    offset: int = 0,
    status_filter: str | None = None,
    ids_filter: list[str] | None = None,
) -> tuple[list[ContentItem], int]:
    """List content items for a library.

    Args:
        db: Database session.
        library_id: Filter by library.
        limit: Max results.
        offset: Skip count.
        status_filter: Optional status filter.
        ids_filter: Optional list of item IDs to return.

    Returns:
        Tuple of (items list, total count).
    """
    query = db.query(ContentItem).filter(ContentItem.library_id == library_id)

    if status_filter:
        query = query.filter(ContentItem.status == status_filter)
    if ids_filter:
        query = query.filter(ContentItem.id.in_(ids_filter))

    total = query.count()
    items = query.order_by(ContentItem.created_at.desc()).offset(offset).limit(limit).all()
    return items, total
