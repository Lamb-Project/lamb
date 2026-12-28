"""Prepare queued documents: read the Library, cut, embed and store in one step.

It runs with the Library's import queue, so one LAMB worker does it. A document
appears in the search only when all its passages and vectors are stored.
"""
import asyncio
import json
import logging
from contextlib import suppress
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, case, delete, insert, or_, select, update

from lamb.knowledge import access, chunking, embeddings, operations
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ContentItem, KnowledgeBase, KnowledgeBuild, KnowledgePassage, KnowledgeSource
from lamb.library.services import content_service

logger = logging.getLogger(__name__)

POLL_SECONDS = 1.0
CONCURRENT = 2
# After a provider failure. The document fails when no delay is left.
RETRY_SECONDS = (10, 60, 300, 1800)
# A corrected document keeps answering while it is prepared again. Without a result by then, it is tried again.
UPDATE_SECONDS = 900

_task: asyncio.Task | None = None
_stop: asyncio.Event | None = None


def recover() -> None:
    """LAMB stopped while preparing these. Nothing of them was stored."""
    with get_session_direct() as db:
        unfinished = update(KnowledgeSource).where(KnowledgeSource.status == "processing")
        db.execute(unfinished.where(KnowledgeSource.attempts > len(RETRY_SECONDS)).values(
            status="failed", problem="other"))
        db.execute(unfinished.values(status="pending"))
        db.execute(update(KnowledgeSource).where(KnowledgeSource.changed_at.is_not(None)).values(
            next_attempt=datetime.now(UTC)))
        # This was the last attempt of a correction. The earlier passages keep answering.
        db.execute(update(KnowledgeSource).where(
            KnowledgeSource.changed_at.is_not(None), KnowledgeSource.problem.is_(None),
            KnowledgeSource.attempts >= operations.MAX_ATTEMPTS).values(problem="other"))
        db.commit()


def _claim() -> dict | None:
    """The next document whose import has ended."""
    with get_session_direct() as db:
        row = db.execute(
            select(KnowledgeSource, KnowledgeBuild, ContentItem)
            .join(KnowledgeBuild, KnowledgeSource.build_id == KnowledgeBuild.id)
            .join(ContentItem, KnowledgeSource.item_id == ContentItem.id)
            .where(or_(KnowledgeSource.status == "pending", and_(
                       KnowledgeSource.status == "ready", KnowledgeSource.changed_at.is_not(None),
                       KnowledgeSource.attempts < operations.MAX_ATTEMPTS)),
                   KnowledgeSource.next_attempt <= datetime.now(UTC),
                   or_(ContentItem.status == "ready", ContentItem.status == "failed"))
            .order_by(KnowledgeSource.next_attempt, KnowledgeSource.id).limit(1)).one_or_none()
        if row is None:
            return None
        source, build, item = row
        if item.status == "failed":
            source.status, source.problem = "failed", "import_failed"
            operations.settle(db, build.knowledge_base_id)
            db.commit()
            return {}
        if source.status == "ready":
            source.next_attempt = datetime.now(UTC) + timedelta(seconds=UPDATE_SECONDS)
        else:
            source.status = "processing"
        source.problem = None
        source.attempts += 1
        source.updated_at = claimed = datetime.now(UTC)
        organization = db.get(KnowledgeBase, build.knowledge_base_id).organization_id
        db.commit()
        return {"source": source.id, "item": item.id, "claimed": claimed, "status": source.status,
                "changed": source.changed_at, "kb": build.knowledge_base_id,
                "settings": json.loads(build.settings), "attempts": source.attempts,
                "organization": organization, "title": item.title,
                "library": item.library_id, "where": (item.organization_id, item.library_id, item.id)}


def _still_mine(job: dict):
    """SQLite can give the number of a removed document to a new one, so the number alone is not enough."""
    return and_(KnowledgeSource.id == job["source"], KnowledgeSource.item_id == job["item"],
                KnowledgeSource.status == job["status"], KnowledgeSource.updated_at == job["claimed"])


def _read(job: dict) -> list[chunking.Passage]:
    return chunking.split(content_service.read_pages(*job["where"]), job["settings"]["passage_bytes"])


def _store(job: dict, found: list[chunking.Passage], vectors) -> None:
    with get_session_direct() as db:
        # Take the write lock first. The document may have been removed meanwhile.
        kept = db.execute(update(KnowledgeSource).where(_still_mine(job)).values(
            status="ready", problem=None, passage_count=len(found), dimensions=vectors.shape[1],
            vectors=vectors.tobytes(), updated_at=datetime.now(UTC),
            # A correction made meanwhile still waits for its turn.
            changed_at=case((KnowledgeSource.changed_at == job["changed"], None), else_=KnowledgeSource.changed_at),
        )).rowcount
        if not kept:
            return
        db.execute(delete(KnowledgePassage).where(KnowledgePassage.source_id == job["source"]))
        db.execute(insert(KnowledgePassage), [
            {"source_id": job["source"], "position": position, "text": passage.text,
             "headings": json.dumps(passage.headings, ensure_ascii=False) if passage.headings else None,
             "first_page": passage.first_page, "last_page": passage.last_page}
            for position, passage in enumerate(found)])
        operations.settle(db, job["kb"])
        db.commit()


def _fail(job: dict, problem: str, *, retry: bool = False) -> None:
    delay = RETRY_SECONDS[job["attempts"] - 1] if retry and job["attempts"] <= len(RETRY_SECONDS) else None
    values = {"problem": problem, "updated_at": datetime.now(UTC)}
    if delay is not None:
        values["next_attempt"] = datetime.now(UTC) + timedelta(seconds=delay)
    if job["status"] == "ready" and problem != "no_text":
        # The earlier passages keep answering.
        if delay is None:
            values["attempts"] = operations.MAX_ATTEMPTS
    else:
        values["status"] = "pending" if delay is not None else "failed"
        if job["status"] == "ready":
            values.update(changed_at=None, vectors=None, passage_count=0)
    with get_session_direct() as db:
        # A correction made meanwhile starts its own attempts. This failure is about the earlier text.
        corrected = db.execute(update(KnowledgeSource).where(
            _still_mine(job), KnowledgeSource.changed_at.is_distinct_from(job["changed"])).values(
            status="ready" if job["status"] == "ready" else "pending", updated_at=datetime.now(UTC))).rowcount
        if not corrected and not db.execute(update(KnowledgeSource).where(_still_mine(job)).values(**values)).rowcount:
            return
        operations.settle(db, job["kb"])
        db.commit()


async def _prepare(job: dict) -> None:
    from lamb import service_log
    try:
        # The Library may have stopped being shared with the owner since the document was added.
        if not await asyncio.to_thread(access.readable, job["kb"], [job["library"]]):
            return await asyncio.to_thread(_fail, job, "no_access")
        found = await asyncio.to_thread(_read, job)
        if not found:
            return await asyncio.to_thread(_fail, job, "no_text")
        texts = [chunking.for_embedding(job["title"], passage) for passage in found]
        vectors = await embeddings.embed(job["organization"], job["settings"]["embedding"], texts)
        await asyncio.to_thread(_store, job, found, vectors)
    except embeddings.EmbeddingError as error:
        logger.warning("Knowledge Base document not prepared: %s", error.problem)
        await asyncio.to_thread(_fail, job, error.problem, retry=error.retry)
        if job["organization"].isdigit():
            await asyncio.to_thread(service_log.record, int(job["organization"]), "knowledge", error=error,
                                    reason="configuration" if error.problem == "not_configured" else None)
    except Exception:
        logger.exception("Knowledge Base document %s could not be prepared", job["source"])
        await asyncio.to_thread(_fail, job, "other")


async def _slot(stop: asyncio.Event, turn: asyncio.Lock) -> None:
    while not stop.is_set():
        try:
            async with turn:
                job = await asyncio.to_thread(_claim)
            if job is not None:
                if job:
                    await _prepare(job)
                continue
        except Exception:
            logger.exception("Could not read the Knowledge Base queue")
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), POLL_SECONDS)


async def _run(stop: asyncio.Event) -> None:
    turn = asyncio.Lock()
    slots = [asyncio.create_task(_slot(stop, turn)) for _ in range(CONCURRENT)]
    await stop.wait()
    # Do not wait for a slow provider. The next start prepares the document again.
    await asyncio.wait(slots, timeout=2)
    for slot in slots:
        slot.cancel()
    await asyncio.gather(*slots, return_exceptions=True)


async def start() -> None:
    global _stop, _task
    if _task is None:
        await asyncio.to_thread(recover)
        _stop = asyncio.Event()
        _task = asyncio.create_task(_run(_stop))


async def stop() -> None:
    global _stop, _task
    if _task is not None:
        _stop.set()
        await _task
        _task = _stop = None
