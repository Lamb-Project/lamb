"""Write the common format of a converted document.

The converter process imports this after LAMB has cleared its environment, so
keep it free of settings, database models and anything else that needs them.
"""

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PERMALINK_PREFIX = "/docs"


def sanitize_filename(name: str) -> str:
    """Remove path-traversal characters from a filename.

    Strips directory separators and relative path components to prevent
    writing or reading outside the expected directory.

    Args:
        name: Raw filename string.

    Returns:
        Sanitized filename safe for use in file paths.
    """
    # Take only the final component (no directory traversal).
    name = Path(name).name
    # Remove any remaining suspicious characters.
    name = name.replace("\x00", "").strip()
    if not name or name in (".", ".."):
        name = "unnamed"
    return name


def write_structured_content(
    item_id: str,
    library_id: str,
    organization_id: str,
    title: str,
    full_text: str,
    pages: list,
    images: list,
    item_metadata: dict[str, Any],
    source_ref: dict[str, Any],
    original_filename: str | None = None,
    *,
    destination: Path,
) -> Path:
    """Write the common structured format to disk.

    Creates the directory tree::

        {destination}/
            metadata.json
            source_ref.json
            content/full.md
            content/pages/page_001.md
            content/images/img_001.png

    Args:
        item_id: Content item UUID.
        library_id: Parent library UUID.
        organization_id: Organization ID.
        title: Document title.
        full_text: Full markdown content.
        pages: List of PageContent objects.
        images: List of ExtractedImage objects.
        item_metadata: Metadata dict from the plugin.
        source_ref: Source reference dict from the plugin.
        original_filename: Filename of the uploaded document. LAMB stores the file
            itself. A converter never supplies the original of an item.
        destination: The item's folder, outside the served tree.

    Returns:
        The folder of the item.
    """
    base_dir = destination
    base_dir.mkdir(parents=True, exist_ok=True)

    permalink_base = f"{PERMALINK_PREFIX}/{organization_id}/{library_id}/{item_id}"

    original_permalink = None
    if original_filename:
        original_permalink = f"{permalink_base}/original/{sanitize_filename(original_filename)}"

    # --- Full markdown ---
    content_dir = base_dir / "content"
    content_dir.mkdir(exist_ok=True)

    full_md_path = content_dir / "full.md"
    full_md_path.write_text(full_text, encoding="utf-8")
    full_md_permalink = f"{permalink_base}/content/full.md"

    # --- Per-page files ---
    page_permalinks = []
    pages_dir = content_dir / "pages"
    if pages:
        pages_dir.mkdir(exist_ok=True)
        for page in pages:
            page_filename = f"page_{page.page_number:03d}.md"
            page_path = pages_dir / page_filename
            page_path.write_text(page.text, encoding="utf-8")
            page_permalinks.append(
                f"{permalink_base}/content/pages/{page_filename}"
            )

    # --- Extracted images ---
    image_permalinks = []
    images_dir = content_dir / "images"
    if images:
        images_dir.mkdir(exist_ok=True)
        for img in images:
            safe_name = sanitize_filename(img.filename)
            img_path = images_dir / safe_name
            img_path.write_bytes(img.data)
            image_permalinks.append(
                f"{permalink_base}/content/images/{safe_name}"
            )

    # --- source_ref.json ---
    source_ref_path = base_dir / "source_ref.json"
    source_ref_path.write_text(
        json.dumps(source_ref, indent=2, default=str),
        encoding="utf-8",
    )

    # --- metadata.json (with permalinks) ---
    metadata_obj = {
        "item_id": item_id,
        "title": title,
        **item_metadata,
        "permalinks": {
            "original": original_permalink,
            "full_markdown": full_md_permalink,
            "pages": page_permalinks,
            "images": image_permalinks,
        },
        "source_ref": source_ref,
    }
    metadata_path = base_dir / "metadata.json"
    metadata_path.write_text(
        json.dumps(metadata_obj, indent=2, default=str),
        encoding="utf-8",
    )

    logger.info("Wrote structured content for item %s at %s", item_id, base_dir)
    return base_dir
