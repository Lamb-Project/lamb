"""Orchestrates document import: queues jobs and executes them.

This module is the bridge between the API layer (which queues jobs) and the
plugin layer (which does the actual conversion). It also writes the
structured content to disk and updates database records.
"""

import json
import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from config import CONTENT_DIR, PERMALINK_PREFIX
from database.models import ContentImage, ContentItem, ImportJob
from sqlalchemy.orm import Session
from tasks.worker import store_api_keys

from services.library_service import ensure_organization

logger = logging.getLogger(__name__)


def queue_file_import(
    db: Session,
    library_id: str,
    organization_id: str,
    title: str,
    plugin_name: str,
    file_path: str,
    original_filename: str,
    content_type: str | None = None,
    file_size: int | None = None,
    plugin_params: dict[str, Any] | None = None,
    api_keys: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Create a content item and queue an import job for a file upload.

    Args:
        db: Database session.
        library_id: Parent library UUID.
        organization_id: Organization ID.
        title: Document title.
        plugin_name: Import plugin to use.
        file_path: Path to the uploaded file on disk.
        original_filename: Original filename from the upload.
        content_type: MIME type.
        file_size: File size in bytes.
        plugin_params: Plugin-specific parameters.
        api_keys: Org API keys (held in memory until processing starts).

    Returns:
        Tuple of (content_item_id, job_id).
    """
    item_id = str(uuid.uuid4())
    job_id = str(uuid.uuid4())

    ensure_organization(db, organization_id)

    permalink_base = f"{PERMALINK_PREFIX}/{organization_id}/{library_id}/{item_id}"

    item = ContentItem(
        id=item_id,
        library_id=library_id,
        organization_id=organization_id,
        title=title,
        source_type="file",
        original_filename=original_filename,
        content_type=content_type,
        file_size=file_size,
        base_path=str(CONTENT_DIR / organization_id / library_id / item_id),
        permalink_base=permalink_base,
        import_plugin=plugin_name,
        import_params=json.dumps(plugin_params) if plugin_params else None,
        status="pending",
    )
    db.add(item)

    job = ImportJob(
        id=job_id,
        content_item_id=item_id,
        library_id=library_id,
        organization_id=organization_id,
        source_type="file",
        plugin_name=plugin_name,
        plugin_params=json.dumps(plugin_params) if plugin_params else None,
        source_path=file_path,
        title=title,
        status="pending",
    )
    db.add(job)
    db.commit()
    store_api_keys(job_id, api_keys)

    logger.info(
        "Queued file import: item=%s, job=%s, plugin=%s",
        item_id,
        job_id,
        plugin_name,
    )
    return item_id, job_id


def queue_url_import(
    db: Session,
    library_id: str,
    organization_id: str,
    title: str,
    plugin_name: str,
    url: str,
    plugin_params: dict[str, Any] | None = None,
    api_keys: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Create a content item and queue an import job for a URL.

    Args:
        db: Database session.
        library_id: Parent library UUID.
        organization_id: Organization ID.
        title: Document title.
        plugin_name: Import plugin to use.
        url: URL to import.
        plugin_params: Plugin-specific parameters.
        api_keys: Org API keys.

    Returns:
        Tuple of (content_item_id, job_id).
    """
    item_id = str(uuid.uuid4())
    job_id = str(uuid.uuid4())

    ensure_organization(db, organization_id)

    permalink_base = f"{PERMALINK_PREFIX}/{organization_id}/{library_id}/{item_id}"

    item = ContentItem(
        id=item_id,
        library_id=library_id,
        organization_id=organization_id,
        title=title,
        source_type="url",
        source_url=url,
        base_path=str(CONTENT_DIR / organization_id / library_id / item_id),
        permalink_base=permalink_base,
        import_plugin=plugin_name,
        import_params=json.dumps(plugin_params) if plugin_params else None,
        status="pending",
    )
    db.add(item)

    job = ImportJob(
        id=job_id,
        content_item_id=item_id,
        library_id=library_id,
        organization_id=organization_id,
        source_type="url",
        plugin_name=plugin_name,
        plugin_params=json.dumps(plugin_params) if plugin_params else None,
        source_url=url,
        title=title,
        status="pending",
    )
    db.add(job)
    db.commit()
    store_api_keys(job_id, api_keys)

    logger.info("Queued URL import: item=%s, job=%s, url=%s", item_id, job_id, url)
    return item_id, job_id


def queue_youtube_import(
    db: Session,
    library_id: str,
    organization_id: str,
    title: str,
    plugin_name: str,
    video_url: str,
    plugin_params: dict[str, Any] | None = None,
    api_keys: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Create a content item and queue an import job for a YouTube video.

    Args:
        db: Database session.
        library_id: Parent library UUID.
        organization_id: Organization ID.
        title: Document title.
        plugin_name: Import plugin to use.
        video_url: YouTube video URL.
        plugin_params: Plugin-specific parameters.
        api_keys: Org API keys.

    Returns:
        Tuple of (content_item_id, job_id).
    """
    item_id = str(uuid.uuid4())
    job_id = str(uuid.uuid4())

    ensure_organization(db, organization_id)

    permalink_base = f"{PERMALINK_PREFIX}/{organization_id}/{library_id}/{item_id}"

    item = ContentItem(
        id=item_id,
        library_id=library_id,
        organization_id=organization_id,
        title=title,
        source_type="youtube",
        source_url=video_url,
        base_path=str(CONTENT_DIR / organization_id / library_id / item_id),
        permalink_base=permalink_base,
        import_plugin=plugin_name,
        import_params=json.dumps(plugin_params) if plugin_params else None,
        status="pending",
    )
    db.add(item)

    job = ImportJob(
        id=job_id,
        content_item_id=item_id,
        library_id=library_id,
        organization_id=organization_id,
        source_type="youtube",
        plugin_name=plugin_name,
        plugin_params=json.dumps(plugin_params) if plugin_params else None,
        source_url=video_url,
        title=title,
        status="pending",
    )
    db.add(job)
    db.commit()
    store_api_keys(job_id, api_keys)

    logger.info("Queued YouTube import: item=%s, job=%s", item_id, job_id)
    return item_id, job_id


# ---------------------------------------------------------------------------
# Job execution (called by the worker in tasks/worker.py)
# ---------------------------------------------------------------------------


def publish_import(db: Session, job_id: str, stage: Path) -> bool:
    """Publish a complete child result, provided the same item is still present."""
    from sqlalchemy import text

    prepared = stage / "item"
    metadata = json.loads((prepared / "metadata.json").read_text(encoding="utf-8"))
    summary = json.loads((stage / "summary.json").read_text(encoding="utf-8"))

    # Serialize the short publication step with deletion. A late or abandoned
    # child never has a database handle or writes under the live content tree.
    db.execute(text("BEGIN IMMEDIATE"))
    job = db.get(ImportJob, job_id)
    if not job or job.status != "processing":
        return False
    item = db.get(ContentItem, job.content_item_id)
    if not item or (item.library_id, item.organization_id) != (job.library_id, job.organization_id):
        job.status = "failed"
        job.error_message = "The item was removed during import."
        job.completed_at = datetime.now(UTC)
        db.commit()
        return False

    directory = CONTENT_DIR
    for component in (item.organization_id, item.library_id, item.id):
        if not component or component in {".", ".."} or Path(component).name != component:
            raise ValueError("Invalid content location")
        directory /= component
        if directory.is_symlink():
            raise ValueError("Invalid content location")
    directory.parent.mkdir(parents=True, exist_ok=True)
    if directory.exists():
        raise FileExistsError("An existing item directory needs review.")

    for image, link in zip(summary["images"], metadata["permalinks"]["images"], strict=True):
        db.add(
            ContentImage(
                id=str(uuid.uuid4()),
                content_item_id=item.id,
                image_path=f"content/images/{Path(link).name}",
                llm_description=image["description"],
                page_number=image["page"],
            )
        )

    item.status = "ready"
    item.error_message = None
    item.base_path = str(directory)
    item.full_markdown_path = str(directory / "content" / "full.md")
    item.page_count = summary["page_count"]
    item.image_count = len(summary["images"])
    item.metadata_ = json.dumps(metadata)
    item.source_ref = json.dumps(metadata["source_ref"])
    item.processing_stats = json.dumps(metadata.get("processing_stats"))
    item.updated_at = datetime.now(UTC)
    if metadata.get("file_size") is not None:
        item.file_size = metadata["file_size"]
    if metadata.get("content_type"):
        item.content_type = metadata["content_type"]
    job.status = "completed"
    job.completed_at = item.updated_at
    job.error_message = None
    db.flush()
    prepared.rename(directory)
    try:
        db.commit()
    except Exception:
        directory.rename(prepared)
        raise
    if job.source_path:
        try:
            Path(job.source_path).unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove the temporary file for job %s", job_id)
    return True
