"""Uploaded files waiting for their import."""

import hashlib
import logging
import time
import uuid
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select

from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ImportJob
from lamb.library.services.item_writer import sanitize_filename
from lamb.library.settings import UPLOAD_DIR

logger = logging.getLogger(__name__)
_MAX_AGE_SECONDS = 2 * 60 * 60


class TooLarge(Exception):
    """The upload exceeds the configured size."""


def save(stream: BinaryIO, filename: str | None, limit: int) -> tuple[Path, str]:
    """Keep the upload. Return its path and SHA-256 digest."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    path = UPLOAD_DIR / f"{uuid.uuid4().hex}_{sanitize_filename(filename or '')}"
    try:
        size, digest = 0, hashlib.sha256()
        with path.open("wb") as output:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise TooLarge
                output.write(chunk)
                digest.update(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path, digest.hexdigest()


def locate(source_path: str) -> Path:
    """Jobs queued before the Library moved into LAMB name the folder of the old container."""
    path = Path(source_path)
    moved = UPLOAD_DIR / path.name
    return moved if path.parent.name == UPLOAD_DIR.name and moved.is_file() else path


def purge_stale_uploads() -> None:
    """Remove old files that no unfinished job needs."""
    if not UPLOAD_DIR.exists():
        return
    with get_session_direct() as db:
        waiting = {Path(path).name for path in db.scalars(select(ImportJob.source_path).where(
            ImportJob.source_path.is_not(None), ImportJob.status.in_(("pending", "processing"))))}
    cutoff = time.time() - _MAX_AGE_SECONDS
    removed = 0
    for entry in UPLOAD_DIR.iterdir():
        try:
            if entry.name not in waiting and entry.is_file() and entry.stat().st_mtime < cutoff:
                entry.unlink()
                removed += 1
        except OSError:
            logger.warning("Failed to remove stale upload %s", entry, exc_info=True)
    if removed:
        logger.info("Purged %d stale upload(s) from %s", removed, UPLOAD_DIR)
