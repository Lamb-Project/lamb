"""Durable, database-first deletion for the Library's local files."""

import fcntl
import json
import logging
import shutil
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from lamb.knowledge.operations import settle_all
from lamb.library.settings import CONTENT_DIR, DATA_DIR, UPLOAD_DIR
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ContentItem, FileCleanup, ImportJob, Library
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)
_UPLOADS = UPLOAD_DIR


class CleanupConflict(Exception):
    """The target is not safe to reuse or remove."""


@dataclass(frozen=True)
class Receipt:
    id: str
    complete: bool = False

    def response(self) -> dict[str, str]:
        return {"cleanup_id": self.id, "cleanup_status": "complete" if self.complete else "pending"}


def _single_name(name: str) -> bool:
    return bool(name and name not in {".", ".."} and Path(name).name == name and "\x00" not in name)


def _target(org: str, library: str, item: str | None) -> Path:
    target = CONTENT_DIR
    for part in (org, library) if item is None else (org, library, item):
        if not _single_name(part):
            raise CleanupConflict("Invalid cleanup target")
        target /= part
        if target.is_symlink():
            raise CleanupConflict("Cleanup refuses linked directories")
    return target


def check_available(db: Session, library_id: str) -> None:
    """Call after inserting the new library and before committing its transaction."""
    pending = db.scalar(select(FileCleanup.id).where(FileCleanup.library_id == library_id).limit(1))
    if pending:
        raise CleanupConflict("Previous files for this library are still being removed")


def remove(
    db: Session, library: str, item: str | None = None, organization: str | None = None
) -> Receipt | None:
    """Remove access and persist the cleanup request with one SQLite commit."""
    # Start with a write, so concurrent requests serialize before inspecting
    # the queue. SQLite cascades delete children without loading entire courses.
    if item is None:
        stmt = delete(Library).where(Library.id == library).returning(Library.organization_id)
    else:
        stmt = delete(ContentItem).where(ContentItem.id == item, ContentItem.library_id == library)
        if organization is not None:
            stmt = stmt.where(ContentItem.organization_id == organization)
        stmt = stmt.returning(
            ContentItem.organization_id,
            ContentItem.file_size,
            ContentItem.page_count,
            ContentItem.image_count,
            ContentItem.status,
        )
    row = db.execute(stmt.execution_options(synchronize_session=False)).one_or_none()
    if row is None:
        existing = select(FileCleanup.id).where(
            FileCleanup.library_id == library,
            FileCleanup.item_id == item,
        )
        if organization is not None:
            existing = existing.where(FileCleanup.organization_id == organization)
        ticket = db.scalar(existing)
        db.rollback()
        return Receipt(ticket) if ticket else None

    org = row.organization_id
    _target(org, library, item)
    settle_all(db, org)
    jobs = delete(ImportJob).where(
        ImportJob.library_id == library, ImportJob.organization_id == org
    )
    if item is not None:
        jobs = jobs.where(ImportJob.content_item_id == item)
    removed = db.execute(
        jobs.returning(ImportJob.source_path).execution_options(
            synchronize_session=False
        )
    ).all()
    # Only the upload basename is needed. Never take a deletion path from the job.
    # An installation that moved into LAMB kept the folder, under another parent.
    uploads = [
        Path(job.source_path).name
        for job in removed
        if job.source_path and Path(job.source_path).parent.name == _UPLOADS.name
    ]
    small = (
        item is not None
        and row.status == "ready"
        and row.file_size is not None
        and 0 <= row.file_size <= 1024**2
        and row.page_count <= 32
        and row.image_count <= 16
    )
    ticket = str(uuid.uuid4())
    now = datetime.now(UTC)
    db.add(
        FileCleanup(
            id=ticket,
            organization_id=org,
            library_id=library,
            item_id=item,
            uploads=json.dumps(uploads),
            requested_at=now,
            next_attempt=now + timedelta(seconds=1) if small else now,
        )
    )
    db.commit()
    logger.info(
        "Requested file cleanup %s (%s %s)", ticket, "item" if item else "library", item or library
    )
    return Receipt(ticket, bool(small and finish(ticket)))


def _erase(job: FileCleanup) -> None:
    target = _target(job.organization_id, job.library_id, job.item_id)
    try:
        shutil.rmtree(target)
    except FileNotFoundError:
        # A concurrent cleanup could have removed a child. Only a missing
        # root means the whole operation is complete.
        try:
            target.lstat()
        except FileNotFoundError:
            pass
        else:
            raise
    for name in json.loads(job.uploads or "[]"):
        if not _single_name(name) or _UPLOADS.is_symlink():
            raise CleanupConflict("Invalid temporary upload path")
        (_UPLOADS / name).unlink(missing_ok=True)


@contextmanager
def _removing() -> Iterator[bool]:
    """One removal at a time, across threads and LAMB workers. False: another one is running."""
    with (DATA_DIR / ".cleanup.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def finish(ticket: str) -> bool:
    """Idempotent operation. Keep the queue row until all files are gone."""
    with _removing() as free:
        if not free:
            return False
        try:
            with get_session_direct() as db:
                job = db.get(FileCleanup, ticket)
                if job is None or job.completed_at is not None:
                    return True
                model = ContentItem if job.item_id is not None else Library
                if db.get(model, job.item_id or job.library_id) is not None:
                    raise CleanupConflict("A live record exists for this target")
                db.expunge(job)
            # Never keep a database transaction open during recursive IO.
            _erase(job)
        except (OSError, CleanupConflict, ValueError) as error:
            with get_session_direct() as db:
                pending = db.get(FileCleanup, ticket)
                pending.attempts += 1
                delay = min(300, 2 ** min(9, pending.attempts))
                pending.next_attempt = datetime.now(UTC) + timedelta(seconds=delay)
                db.commit()
            logger.warning(
                "Retrying file cleanup %s in %ds (%s)", ticket, delay, type(error).__name__
            )
            return False
        with get_session_direct() as db:
            receipt = db.get(FileCleanup, ticket)
            receipt.organization_id = receipt.library_id = receipt.item_id = receipt.uploads = None
            receipt.completed_at = datetime.now(UTC)
            db.commit()
        logger.info("Completed file cleanup %s", ticket)
        return True


def run_next() -> bool:
    with get_session_direct() as db:
        ticket = db.scalar(
            select(FileCleanup.id)
            .where(
                FileCleanup.completed_at.is_(None),
                FileCleanup.next_attempt <= datetime.now(UTC),
            )
            .order_by(FileCleanup.next_attempt)
            .limit(1)
        )
    return bool(ticket and finish(ticket))


def report_untracked() -> int:
    """Find pre-queue leftovers without inferring an authorized deletion.

    A restore or a database mounted next to the wrong content tree also leaves
    apparently unowned files. Only a committed cleanup ticket permits erasure.
    """
    if not CONTENT_DIR.is_dir():
        return 0
    count = 0
    for org in CONTENT_DIR.iterdir():
        if org.is_symlink() or not org.is_dir():
            continue
        for library in org.iterdir():
            if library.is_symlink() or not library.is_dir():
                continue
            with get_session_direct() as db:
                known = set(
                    db.scalars(
                        select(ContentItem.id).where(
                            ContentItem.organization_id == org.name,
                            ContentItem.library_id == library.name,
                        )
                    )
                )
                queued = set(
                    db.scalars(
                        select(FileCleanup.item_id).where(
                            FileCleanup.organization_id == org.name,
                            FileCleanup.library_id == library.name,
                        )
                    )
                )
            if None in queued:
                continue
            try:
                count += sum(
                    1
                    for child in library.iterdir()
                    if child.name not in known
                    and child.name not in queued
                    and not child.is_symlink()
                    and child.is_dir()
                )
            except FileNotFoundError:
                continue
    if count:
        logger.warning(
            "Found %d content directories without records or deletion tickets. "
            "Preserved for storage review.",
            count,
        )
    return count


def expire_receipts() -> None:
    with get_session_direct() as db:
        db.execute(
            delete(FileCleanup).where(
                FileCleanup.completed_at < datetime.now(UTC) - timedelta(hours=1)
            )
        )
        db.commit()
