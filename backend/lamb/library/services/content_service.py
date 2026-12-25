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
    organization_id: str, library_id: str, item_id: str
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
    return path.read_text(encoding="utf-8")


def read_page_markdown(
    organization_id: str, library_id: str, item_id: str, page_name: str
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
    return path.read_text(encoding="utf-8")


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
