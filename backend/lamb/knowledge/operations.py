"""What LAMB can do with a Knowledge Base.

The Creator routes authenticate and check access before they call these. Each
call opens its own session and blocks, so an async caller runs it in a thread.
"""
import json
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update

from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ContentItem, KnowledgeBase, KnowledgeBuild, KnowledgePassage, KnowledgeSource

DEFAULT_PASSAGE_BYTES = 1200
PASSAGE_BYTES = (300, 1400)
MAX_DOCUMENTS = 200
# The first one, and one after each delay of the worker.
MAX_ATTEMPTS = 5


def _missing() -> HTTPException:
    return HTTPException(status_code=404, detail="Knowledge Base not found.")


def settings_for(embedding: dict, passage_bytes: int | None = None) -> dict:
    wanted = DEFAULT_PASSAGE_BYTES if passage_bytes is None else passage_bytes
    low, high = PASSAGE_BYTES
    if not low <= wanted <= high:
        raise HTTPException(status_code=422, detail=f"Use a passage size from {low} to {high}.")
    return {"passage_bytes": wanted, "embedding": embedding}


def _builds(db, kb_id: str) -> tuple[KnowledgeBuild, KnowledgeBuild | None]:
    """The set of passages in use, and the one that will replace it if a rebuild is running."""
    found = db.scalars(select(KnowledgeBuild).where(KnowledgeBuild.knowledge_base_id == kb_id)
                       .order_by(KnowledgeBuild.active.desc(), KnowledgeBuild.id.desc())).all()
    if not found:
        raise _missing()
    return found[0], found[1] if len(found) > 1 else None


def create(kb_id: str, organization_id: str, settings: dict) -> dict:
    with get_session_direct() as db:
        db.add(KnowledgeBase(id=kb_id, organization_id=str(organization_id)))
        db.flush()
        db.add(KnowledgeBuild(knowledge_base_id=kb_id, settings=json.dumps(settings), active=True))
        db.commit()
    return get(kb_id)


def delete_base(kb_id: str) -> bool:
    with get_session_direct() as db:
        gone = db.execute(delete(KnowledgeBase).where(KnowledgeBase.id == kb_id)).rowcount
        db.commit()
    return bool(gone)


def _document(source: KnowledgeSource, item: ContentItem) -> dict:
    # A document still being imported waits for its Library.
    waiting = source.status == "pending" and item.status in ("pending", "processing")
    return {"item_id": item.id, "library_id": item.library_id, "title": item.title,
            "status": "importing" if waiting else source.status, "problem": source.problem,
            "passage_count": source.passage_count, "added_at": source.created_at,
            "update": _update(source)}


def _update(source: KnowledgeSource) -> str | None:
    """The document was corrected and its earlier passages still answer: new ones are coming, or they failed."""
    if source.status != "ready" or source.changed_at is None:
        return None
    if source.attempts < MAX_ATTEMPTS:
        return "running"
    # The last attempt has ended when it left its problem, or when its time is over.
    over = source.problem or source.next_attempt.replace(tzinfo=UTC) <= datetime.now(UTC)
    return "failed" if over else "running"


def document_changed(db, item_id: str) -> None:
    """Prepare it again in every Knowledge Base. The caller commits."""
    now = datetime.now(UTC)
    db.execute(update(KnowledgeSource).where(
        KnowledgeSource.item_id == item_id, KnowledgeSource.status.in_(("ready", "processing"))).values(
        # A preparation that is running knows its row by updated_at.
        changed_at=now, next_attempt=now, attempts=0, problem=None, updated_at=KnowledgeSource.updated_at))


def get(kb_id: str) -> dict:
    with get_session_direct() as db:
        current, coming = _builds(db, kb_id)

        def documents(build):
            rows = db.execute(select(KnowledgeSource, ContentItem).join(ContentItem)
                              .where(KnowledgeSource.build_id == build.id).order_by(KnowledgeSource.id)).all()
            return [_document(*row) for row in rows]

        return {"id": kb_id, "settings": json.loads(current.settings), "documents": documents(current),
                "rebuild": coming and {"settings": json.loads(coming.settings), "documents": documents(coming)}}


def counts(kb_ids: list[str]) -> dict[str, int]:
    """Documents in each Knowledge Base, for a list of them."""
    with get_session_direct() as db:
        rows = db.execute(
            select(KnowledgeBuild.knowledge_base_id, func.count(KnowledgeSource.id))
            .outerjoin(KnowledgeSource, KnowledgeSource.build_id == KnowledgeBuild.id)
            .where(KnowledgeBuild.active, KnowledgeBuild.knowledge_base_id.in_(kb_ids))
            .group_by(KnowledgeBuild.knowledge_base_id)).all()
    return {kb_id: count for kb_id, count in rows}


def add(kb_id: str, item_ids: list[str], library_id: str | None = None) -> dict:
    """Queue documents. One already there stays as it is, and a failed one is tried again."""
    wanted = list(dict.fromkeys(item_ids))
    if not wanted or len(wanted) > MAX_DOCUMENTS:
        raise HTTPException(status_code=422, detail=f"Add 1 to {MAX_DOCUMENTS} documents at a time.")
    with get_session_direct() as db:
        base = db.get(KnowledgeBase, kb_id)
        if base is None:
            raise _missing()
        allowed = select(ContentItem.id).where(
            ContentItem.id.in_(wanted), ContentItem.organization_id == base.organization_id)
        if library_id is not None:
            allowed = allowed.where(ContentItem.library_id == library_id)
        known = set(db.scalars(allowed))
        if missing := [item for item in wanted if item not in known]:
            raise HTTPException(status_code=404, detail=f"Document not found: {missing[0]}")
        now = datetime.now(UTC)
        for build in filter(None, _builds(db, kb_id)):
            present = {source.item_id: source for source in db.scalars(select(KnowledgeSource).where(
                KnowledgeSource.build_id == build.id, KnowledgeSource.item_id.in_(wanted)))}
            for item in wanted:
                source = present.get(item)
                if source is None:
                    db.add(KnowledgeSource(build_id=build.id, item_id=item))
                elif source.status == "failed" or _update(source) == "failed":
                    source.problem, source.attempts, source.next_attempt = None, 0, now
                    if source.status == "failed":
                        source.status = "pending"
        db.commit()
    return get(kb_id)


def remove(kb_id: str, item_id: str) -> bool:
    """Its passages stop answering at once. The document stays in the Library."""
    with get_session_direct() as db:
        builds = [build.id for build in _builds(db, kb_id) if build]
        gone = db.execute(delete(KnowledgeSource).where(
            KnowledgeSource.build_id.in_(builds), KnowledgeSource.item_id == item_id)).rowcount
        settle(db, kb_id)
        db.commit()
    return bool(gone)


def rebuild(kb_id: str, settings: dict) -> dict:
    """Prepare every document again with other settings. The current passages answer until all are ready."""
    with get_session_direct() as db:
        current, coming = _builds(db, kb_id)
        if coming is not None:
            raise HTTPException(status_code=409, detail="A rebuild is already running. Cancel it first.")
        fresh = KnowledgeBuild(knowledge_base_id=kb_id, settings=json.dumps(settings), active=False)
        db.add(fresh)
        db.flush()
        for item in db.scalars(select(KnowledgeSource.item_id).where(KnowledgeSource.build_id == current.id)
                               .order_by(KnowledgeSource.id)).all():
            db.add(KnowledgeSource(build_id=fresh.id, item_id=item))
        db.flush()
        settle(db, kb_id)
        db.commit()
    return get(kb_id)


def cancel_rebuild(kb_id: str) -> bool:
    with get_session_direct() as db:
        _builds(db, kb_id)
        gone = db.execute(delete(KnowledgeBuild).where(
            KnowledgeBuild.knowledge_base_id == kb_id, KnowledgeBuild.active.is_(False))).rowcount
        db.commit()
    return bool(gone)


def settle(db, kb_id: str) -> None:
    """Switch to a finished rebuild. A document that answers today must be ready in the new set."""
    current, coming = _builds(db, kb_id)
    if coming is None:
        return
    then = dict(db.execute(select(KnowledgeSource.item_id, KnowledgeSource.status)
                           .where(KnowledgeSource.build_id == coming.id)).all())
    now = set(db.scalars(select(KnowledgeSource.item_id).where(
        KnowledgeSource.build_id == current.id, KnowledgeSource.status == "ready")))
    if any(status in ("pending", "processing") or (status == "failed" and item in now)
           for item, status in then.items()):
        return
    db.execute(delete(KnowledgeBuild).where(KnowledgeBuild.id == current.id))
    db.execute(update(KnowledgeBuild).where(KnowledgeBuild.id == coming.id).values(active=True))


def settle_all(db, organization_id: str) -> None:
    """After a removal from a Library, which can take the last document that a rebuild was waiting for."""
    for kb_id in db.scalars(select(KnowledgeBase.id).join(KnowledgeBuild).where(
            KnowledgeBase.organization_id == organization_id, KnowledgeBuild.active.is_(False))).all():
        settle(db, kb_id)


def used_by(library_id: str, item_id: str | None = None) -> list[str]:
    """The Knowledge Bases that hold this document, or any of the Library."""
    query = (select(KnowledgeBuild.knowledge_base_id).distinct()
             .join(KnowledgeSource, KnowledgeSource.build_id == KnowledgeBuild.id)
             .join(ContentItem, ContentItem.id == KnowledgeSource.item_id)
             .where(ContentItem.library_id == library_id).order_by(KnowledgeBuild.knowledge_base_id))
    if item_id is not None:
        query = query.where(ContentItem.id == item_id)
    with get_session_direct() as db:
        return list(db.scalars(query))


def passages(kb_id: str, item_id: str, limit: int = 50, offset: int = 0) -> dict:
    """What a teacher can check: the passages of one document as the assistant receives them."""
    with get_session_direct() as db:
        current, _ = _builds(db, kb_id)
        source = db.scalar(select(KnowledgeSource).where(
            KnowledgeSource.build_id == current.id, KnowledgeSource.item_id == item_id))
        if source is None:
            raise HTTPException(status_code=404, detail="Document not found in this Knowledge Base.")
        rows = db.scalars(select(KnowledgePassage).where(KnowledgePassage.source_id == source.id)
                          .order_by(KnowledgePassage.position).limit(limit).offset(offset)).all()
        return {"total": source.passage_count, "passages": [
            {"position": row.position, "text": row.text, "headings": json.loads(row.headings or "[]"),
             "first_page": row.first_page, "last_page": row.last_page} for row in rows]}
