"""Orchestrates document import: queues jobs and executes them.

This module is the bridge between the API layer (which queues jobs) and the
plugin layer (which does the actual conversion). It also writes the
structured content to disk and updates database records.
"""

import hashlib
import json
import logging
import os
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from lamb.library import summaries
from lamb.library.database.models import ContentImage, ContentItem, ImportJob
from lamb.library.services.item_writer import PERMALINK_PREFIX, sanitize_filename
from lamb.library.services.library_service import ensure_organization
from lamb.library.settings import CONTENT_DIR

logger = logging.getLogger(__name__)


def queue_import(
    db: Session,
    library_id: str,
    organization_id: str,
    title: str,
    plugin_name: str,
    source_type: str,
    *,
    file_path: str | None = None,
    url: str | None = None,
    original_filename: str | None = None,
    content_type: str | None = None,
    file_size: int | None = None,
    plugin_params: dict[str, Any] | None = None,
    content_sha256: str | None = None,
) -> dict[str, Any]:
    """Create a content item and queue its import job in one transaction.

    The job never holds provider keys. The worker reads them from the
    organization when the job starts. A file already in the Library with the
    same import settings gives back its item. If that import failed, the new
    upload tries it again under the same item.

    Args:
        source_type: ``file``, ``url`` or ``youtube``.
        file_path: The uploaded file, for ``file``.
        url: The address, for ``url`` and ``youtube``. For ``file``, the page it comes from.

    Returns:
        The item ID, its job ID, whether the document was already there and whether a failed import is tried again.
    """
    params = json.dumps(plugin_params) if plugin_params else None
    ensure_organization(db, organization_id)
    db.commit()
    # Two requests with the same file must not both find the Library without it.
    db.execute(text("BEGIN IMMEDIATE"))
    known = _same_document(db, library_id, plugin_name, params, original_filename, file_size, content_sha256)
    if known is not None and known.status != "failed":
        job_id = db.scalar(select(ImportJob.id).where(ImportJob.content_item_id == known.id)
                           .order_by(ImportJob.created_at.desc()).limit(1))
        item_id = known.id
        db.commit()
        return {"item_id": item_id, "job_id": job_id, "already_present": True, "retried": False}
    item_id = known.id if known is not None else str(uuid.uuid4())
    job_id = str(uuid.uuid4())
    if known is not None:
        title = known.title
        known.status = "pending"
        known.error_message = known.processing_stats = None
    else:
        db.add(ContentItem(
            id=item_id,
            library_id=library_id,
            organization_id=organization_id,
            title=title,
            source_type=source_type,
            source_url=url,
            content_sha256=content_sha256,
            original_filename=original_filename,
            content_type=content_type,
            file_size=file_size,
            base_path=str(CONTENT_DIR / organization_id / library_id / item_id),
            permalink_base=f"{PERMALINK_PREFIX}/{organization_id}/{library_id}/{item_id}",
            import_plugin=plugin_name,
            import_params=params,
            status="pending",
        ))
    db.add(ImportJob(
        id=job_id,
        content_item_id=item_id,
        library_id=library_id,
        organization_id=organization_id,
        source_type=source_type,
        plugin_name=plugin_name,
        plugin_params=params,
        source_path=file_path,
        source_url=url,
        title=title,
        status="pending",
    ))
    db.commit()
    logger.info("Queued %s import: item=%s, job=%s, plugin=%s", source_type, item_id, job_id, plugin_name)
    return {"item_id": item_id, "job_id": job_id, "already_present": False, "retried": known is not None}


def _same_document(db: Session, library_id: str, plugin_name: str, params: str | None, filename: str | None,
                   size: int | None, digest: str | None) -> ContentItem | None:
    """The newest usable item with these bytes, type and settings. A failed one only if there is no other."""
    if digest is None:
        return None
    candidates = db.scalars(select(ContentItem).where(
        ContentItem.library_id == library_id, ContentItem.source_type == "file",
        (ContentItem.content_sha256 == digest) | (
            ContentItem.content_sha256.is_(None) & (ContentItem.file_size == size)),
    ).order_by(ContentItem.created_at.desc())).all()
    suffix = Path(filename or "").suffix.lower()
    same = []
    for item in candidates:
        if item.content_sha256 is None:
            item.content_sha256 = _original_digest(item)
        if (item.content_sha256, item.import_plugin, item.import_params or None,
                Path(item.original_filename or "").suffix.lower()) == (digest, plugin_name, params, suffix):
            same.append(item)
    return next((item for item in same if item.status != "failed"), same[0] if same else None)


def _original_digest(item: ContentItem) -> str | None:
    folder = CONTENT_DIR / item.organization_id / item.library_id / item.id / "original"
    try:
        [original] = [path for path in folder.iterdir() if path.is_file() and not path.is_symlink()]
        with original.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Job execution (called by the worker in tasks/worker.py)
# ---------------------------------------------------------------------------


def _store_original(source: Path, item: Path, filename: str) -> None:
    """The original is the uploaded file itself, never something the converter wrote."""
    folder = item / "original"
    folder.mkdir()
    target = folder / sanitize_filename(filename)
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def publish_import(db: Session, job_id: str, stage: Path, source: Path | None = None) -> bool:
    """Publish a complete converter result, provided the same item is still present."""
    prepared = stage / "item"
    metadata = json.loads((prepared / "metadata.json").read_text(encoding="utf-8"))
    summary = json.loads((stage / "summary.json").read_text(encoding="utf-8"))

    organization = db.scalar(select(ImportJob.organization_id).where(ImportJob.id == job_id))
    db.commit()
    summarize = organization is not None and summaries.service(organization) is not None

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
        if item.status == "ready":
            raise FileExistsError("An existing item directory needs review.")
        # LAMB stopped between the rename and the commit below. Nobody has seen these files.
        directory.rename(stage / "unfinished")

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
    if summarize:
        summaries.request(db, item.id)
    job.status = "completed"
    job.completed_at = item.updated_at
    job.error_message = None
    db.flush()
    if source is not None:
        _store_original(source, prepared, item.original_filename or source.name)
    prepared.rename(directory)
    try:
        db.commit()
    except Exception:
        directory.rename(prepared)
        raise
    if source is not None:
        try:
            source.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove the temporary file for job %s", job_id)
    return True
