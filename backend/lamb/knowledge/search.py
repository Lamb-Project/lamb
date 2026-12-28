"""Find the passages closest to a question.

Every vector is compared, so the result is exact and a new document needs no index.
"""
import asyncio
import json
from dataclasses import dataclass, field

import numpy as np
from sqlalchemy import select, tuple_

from lamb.knowledge import access, embeddings
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import (
    ContentItem, DocumentSummary, KnowledgeBase, KnowledgeBuild, KnowledgePassage, KnowledgeSource)

QUESTION_SECONDS = 30
MAX_QUESTION = 6000  # Characters. Longer questions are pasted documents.


@dataclass
class Hit:
    kb_id: str
    item_id: str
    library_id: str
    title: str
    text: str
    similarity: float
    headings: list[str]
    first_page: int | None
    last_page: int | None
    position: int
    permalink: str
    source_url: str | None
    filename: str | None
    summary: str | None = None
    organization_id: str = ""

    def metadata(self) -> dict:
        """Where the passage is, for a teacher or a citation."""
        return {name: getattr(self, name) for name in (
            "title", "filename", "library_id", "item_id", "headings", "first_page", "last_page", "position",
            "permalink", "source_url", "summary")}


@dataclass
class Found:
    """``problems`` names the Knowledge Bases that could not be searched. It never means that nothing matched."""

    hits: list[Hit] = field(default_factory=list)
    problems: dict[str, Exception] = field(default_factory=dict)


def _setup(kb_ids: list[str]) -> dict[str, tuple[str, dict]]:
    with get_session_direct() as db:
        rows = db.execute(select(KnowledgeBase.id, KnowledgeBase.organization_id, KnowledgeBuild.settings)
                          .join(KnowledgeBuild).where(KnowledgeBase.id.in_(kb_ids), KnowledgeBuild.active)).all()
    return {kb_id: (organization, json.loads(settings)) for kb_id, organization, settings in rows}


def _find(kb_id: str, question: np.ndarray, top_k: int, leave_out: str | None) -> list[Hit]:
    with get_session_direct() as db:
        ready = select(KnowledgeSource.id, ContentItem.library_id, KnowledgeSource.dimensions).join(
            KnowledgeBuild, KnowledgeSource.build_id == KnowledgeBuild.id).join(
            ContentItem, KnowledgeSource.item_id == ContentItem.id).where(
            KnowledgeBuild.knowledge_base_id == kb_id, KnowledgeBuild.active, KnowledgeSource.status == "ready")
        if leave_out:
            ready = ready.where(KnowledgeSource.item_id != leave_out)
        sources = db.execute(ready).all()
        allowed = access.readable(kb_id, [row.library_id for row in sources]) if sources else set()
        best: list[tuple[float, int, int]] = []
        for source, library, dimensions in sources:
            if library not in allowed:
                continue
            if dimensions != question.shape[0]:
                # The provider changed the model behind the same name. The Knowledge Base needs a rebuild.
                raise embeddings.EmbeddingError("model_changed")
            raw = db.scalar(select(KnowledgeSource.vectors).where(KnowledgeSource.id == source))
            if raw is None:
                continue  # Removed while we were reading.
            scores = np.frombuffer(raw, dtype=np.float32).reshape(-1, dimensions) @ question
            first = np.argsort(-scores, kind="stable")[:top_k]
            best.extend((float(scores[position]), source, int(position)) for position in first)
        best = sorted(best, key=lambda entry: (-entry[0], entry[1], entry[2]))[:top_k]
        rows = db.execute(
            select(KnowledgePassage, ContentItem, DocumentSummary.text).join(
                KnowledgeSource, KnowledgePassage.source_id == KnowledgeSource.id).join(
                ContentItem, KnowledgeSource.item_id == ContentItem.id).outerjoin(
                DocumentSummary, DocumentSummary.item_id == ContentItem.id).where(
                tuple_(KnowledgePassage.source_id, KnowledgePassage.position).in_([entry[1:] for entry in best]))
        ).all() if best else []
    found = {(passage.source_id, passage.position): (passage, item, summary) for passage, item, summary in rows}
    return [_hit(kb_id, score, *found[(source, position)])
            for score, source, position in best if (source, position) in found]


def _hit(kb_id: str, score: float, passage: KnowledgePassage, item: ContentItem, summary: str | None) -> Hit:
    page = f"pages/page_{passage.first_page:03d}.md" if passage.first_page else "full.md"
    return Hit(kb_id=kb_id, item_id=item.id, library_id=item.library_id, title=item.title, text=passage.text,
               similarity=round(score, 4), headings=json.loads(passage.headings or "[]"),
               first_page=passage.first_page, last_page=passage.last_page, position=passage.position,
               permalink=f"{item.permalink_base}/content/{page}", source_url=item.source_url,
               filename=item.original_filename, summary=summary, organization_id=item.organization_id)


async def search(kb_ids: list[str], question: str, top_k: int, leave_out: str | None = None) -> Found:
    """Up to ``top_k`` passages from each Knowledge Base, best first within each one. None from ``leave_out``, a document."""
    found = Found()
    question = " ".join(question.split())[:MAX_QUESTION]
    kb_ids = list(dict.fromkeys(kb_ids))
    if not question or not kb_ids:
        return found
    setups = await asyncio.to_thread(_setup, kb_ids)
    vectors: dict[str, np.ndarray | embeddings.EmbeddingError] = {}
    for kb_id in kb_ids:
        if kb_id not in setups:
            found.problems[kb_id] = embeddings.EmbeddingError("missing")
            continue
        organization, settings = setups[kb_id]
        profile = settings["embedding"]
        # Knowledge Bases with the same model share the question.
        key = json.dumps([organization, profile], sort_keys=True)
        if key not in vectors:
            try:
                vectors[key] = (await embeddings.embed(
                    organization, profile, [question], query=True, timeout=QUESTION_SECONDS))[0]
            except embeddings.EmbeddingError as error:
                vectors[key] = error
        vector = vectors[key]
        if isinstance(vector, embeddings.EmbeddingError):
            found.problems[kb_id] = vector
            continue
        try:
            found.hits.extend(await asyncio.to_thread(_find, kb_id, vector, top_k, leave_out))
        except embeddings.EmbeddingError as error:
            found.problems[kb_id] = error
    # The same document can be in two Knowledge Bases. Send each of its passages once.
    # Compare the exact text: the indentation of an example of code can change what it does.
    # The same words in two chapters are two passages, each with its own place.
    once: dict[tuple, Hit] = {}
    for hit in found.hits:
        once.setdefault((hit.item_id, hit.text, hit.first_page, hit.last_page, *hit.headings), hit)
    found.hits = list(once.values())
    return found
