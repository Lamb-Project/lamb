"""What an assistant receives from the Knowledge Bases inside LAMB."""
from lamb import service_log
from lamb.completions.fixed_document import without_pictures
from lamb.completions.passage_sources import one_line
from lamb.knowledge.search import Hit, search
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="RAG")

# The model must not take a failed search for an empty one.
UNAVAILABLE = "[Some documents could not be searched just now. Say so if the answer depends on them.]"


def _name(hit: Hit) -> str:
    title = one_line(hit.title) or "Document"
    return f"{title}, p. {hit.first_page}" if hit.first_page else title


def _text(hit: Hit) -> str:
    return f"[Source: {_name(hit)}]\n{without_pictures(hit.text).strip()}"


async def retrieve(kb_ids: list[str], question: str, top_k: int, organization_id: int | None,
                   leave_out: str | None = None) -> dict:
    """The context, and its sources as the prompt lists them. ``leave_out`` is a document the model already has."""
    try:
        found = await search(kb_ids, question, top_k, leave_out)
        hits, problems = found.hits, list(found.problems.values())
    except Exception as error:
        logger.error("Knowledge Base search failed (%s)", type(error).__name__)
        hits, problems = [], [error]
    for error in problems:
        problem = getattr(error, "problem", None)
        service_log.record(organization_id, "retrieval", error=error,
                           reason="configuration" if problem in ("not_configured", "missing") else None)
    parts, described = [], set()
    for hit in hits:
        # Once for each document, before its first passage.
        if hit.summary and hit.item_id not in described:
            described.add(hit.item_id)
            parts.append(f"[About {one_line(hit.title) or 'Document'}]\n{hit.summary}")
        parts.append(_text(hit))
    if problems:
        parts.append(UNAVAILABLE)
    sources = [{"title": _name(hit), "similarity": hit.similarity, "item_id": hit.item_id,
                **({"url": hit.source_url} if hit.source_url else {}),
                **({"page": hit.first_page} if hit.first_page else {})} for hit in hits]
    answer = {"context": "\n\n".join(parts), "sources": sources}
    if problems and not hits:
        answer["error"] = "The Knowledge Bases could not be searched"
    return answer
