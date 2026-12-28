"""What an assistant receives from the Knowledge Bases inside LAMB."""
import asyncio

from lamb import figure_links, service_log
from lamb.completions.fixed_document import PICTURE, without_pictures
from lamb.completions.passage_sources import one_line
from lamb.knowledge import figures
from lamb.knowledge.chunking import HEADING, plain
from lamb.knowledge.search import Hit, search
from lamb.library.services.content_service import FIGURE
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="RAG")

# The model must not take a failed search for an empty one.
UNAVAILABLE = "[Some documents could not be searched just now. Say so if the answer depends on them.]"


def _name(hit: Hit) -> str:
    title = one_line(hit.title) or "Document"
    if not hit.first_page:
        return title
    several = hit.last_page and hit.last_page != hit.first_page
    return f"{title}, pp. {hit.first_page}–{hit.last_page}" if several else f"{title}, p. {hit.first_page}"


def _section(hit: Hit) -> str:
    """The chapter and section of a passage. Without them a model asked for the chapter makes one up."""
    headings = list(hit.headings)
    opening = HEADING.match(hit.text.lstrip().partition("\n")[0])
    if headings and opening and plain(opening[2]) == headings[-1]:
        headings.pop()  # The passage starts with it.
    trail = " > ".join(filter(None, map(one_line, headings)))
    return f"[Section: {trail}]\n" if trail else ""


def _text(hit: Hit, links: bool = False) -> str:
    def linked(found):
        figure = FIGURE.fullmatch(found[0])
        described = figure and figure[1].strip()
        return figure_links.link(described, figure_links.code(hit.item_id, figure[3])) if described else without_pictures(found[0])

    text = PICTURE.sub(linked, hit.text) if links else without_pictures(hit.text)
    return f"[Source: {_name(hit)}]\n{_section(hit)}{text.strip()}"


async def retrieve(kb_ids: list[str], question: str, top_k: int, organization_id: int | None,
                   leave_out: str | None = None, *, link_documents: bool = False) -> dict:
    """The context, its figures, and its sources as the prompt lists them. ``leave_out`` is a document the model already has.

    ``linked_context`` is the same context for a reader that can show the figures."""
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
    parts, linked, described = [], [], set()
    for hit in hits:
        # Once for each document, before its first passage.
        if hit.summary and hit.item_id not in described:
            described.add(hit.item_id)
            about = f"[About {one_line(hit.title) or 'Document'}]\n{hit.summary}"
            parts.append(about)
            linked.append(about)
        parts.append(_text(hit))
        linked.append(_text(hit, links=True))
    if problems:
        parts.append(UNAVAILABLE)
        linked.append(UNAVAILABLE)
    sources = [{"title": _name(hit), "similarity": hit.similarity, "item_id": hit.item_id,
                **({"url": hit.source_url} if hit.source_url else {}),
                **({"page": hit.first_page, "last_page": hit.last_page or hit.first_page} if hit.first_page else {})}
               for hit in hits]
    answer = {"context": "\n\n".join(parts), "sources": sources, "figures": figures.of(hits, _name)}
    if link_documents:
        from lamb.knowledge.documents import offer
        answer["documents"] = await asyncio.to_thread(offer, hits, sources)
    if any(figure["description"] for figure in answer["figures"]):
        answer["linked_context"] = "\n\n".join([*linked, figure_links.REQUEST])
    if problems and not hits:
        answer["error"] = "The Knowledge Bases could not be searched"
    return answer
