"""Original files cited in a saved chat (#839). A citation code itself grants no access."""
from fastapi import HTTPException
from fastapi.responses import FileResponse

from lamb import figure_links
from lamb.database_manager import LambDatabaseManager
from lamb.knowledge import access
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ContentItem, KnowledgeBuild, KnowledgeSource
from lamb.library.services.content_service import get_original_path
from lamb.native_chat import figure
from lamb.services.assistant_config_rules import parsed_metadata
from lamb.services.rag_collections import kbs_inside_lamb


def enabled(settings: dict) -> bool:
    options = settings.get("capabilities")
    return (settings.get("rag_processor") == "context_aware_rag" and isinstance(options, dict)
            and options.get("cited_documents") is True)


def offer(hits, sources) -> list[dict]:
    """Give the model a link only in Available Sources. The system prompt decides whether to cite."""
    offered = {}
    for hit, source in zip(hits, sources):
        if hit.source_url or not hit.filename:
            continue
        where = (hit.organization_id, hit.library_id, hit.item_id)
        if not get_original_path(*where, hit.filename):
            continue
        code = figure_links.code(hit.item_id, f"document:{hit.first_page or 1}")
        source["url"] = f"document:{code}"
        offered[code] = {"code": code, "kb": hit.kb_id, "where": where,
                         "source": source["title"], "page": hit.first_page or 1}
    return list(offered.values())


def open_cited(chat, assistant_id: int, code: str) -> FileResponse:
    """Called after the route has checked the reader and the chat. Recheck all current grants."""
    missing = HTTPException(404, "Document unavailable")
    entry = figure(chat, code, document=True)
    if not entry:
        raise missing
    assistant = LambDatabaseManager().get_assistant_by_id(assistant_id)
    if not assistant or not assistant.enabled or not enabled(parsed_metadata(assistant.metadata)):
        raise missing
    org, library, item = entry["where"]
    kb = entry["kb"]
    if kb not in kbs_inside_lamb(assistant.RAG_collections) or library not in access.readable(kb, [library]):
        raise missing
    with get_session_direct() as db:
        # A document can leave the Knowledge Base while its Library and original file remain.
        name = db.query(ContentItem.original_filename).join(
            KnowledgeSource, KnowledgeSource.item_id == ContentItem.id).join(
            KnowledgeBuild, KnowledgeBuild.id == KnowledgeSource.build_id).filter(
            ContentItem.id == item, ContentItem.library_id == library, ContentItem.organization_id == org,
            KnowledgeBuild.knowledge_base_id == kb, KnowledgeBuild.active, KnowledgeSource.status == "ready").scalar()
    path = name and get_original_path(org, library, item, name)
    if not path:
        raise missing
    pdf = path.suffix.lower() == ".pdf"
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if pdf:
        headers["X-Lamb-Page"] = str(entry["page"])
    return FileResponse(path, filename=path.name, media_type="application/pdf" if pdf else "application/octet-stream",
                        content_disposition_type="inline" if pdf else "attachment", headers=headers)
