"""Knowledge Bases for the Creator: built inside LAMB from Library documents.

The Knowledge Bases of the old KB Server appear in the same lists. The functions
in ``legacy_knowledge`` read and delete those. Nothing new is ingested there.
"""
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from lamb import service_log
from lamb.auth_context import AuthContext, allows_organization_shares, get_auth_context
from lamb.knowledge import access, embeddings, operations, search
from lamb.database_manager import LambDatabaseManager
from lamb.library import settings as library_settings
from lamb.logging_config import get_logger

from . import legacy_knowledge as legacy
from .knowledgebase_classes import KnowledgeBaseCreate, KnowledgeBaseQuery, KnowledgeBaseUpdate

logger = get_logger(__name__, component="KB")
router = APIRouter(tags=["Knowledge Base Management"])
_db = LambDatabaseManager()

PROBLEMS = {
    "not_configured": "Your organization has no provider for embeddings. Ask its administrator to configure one.",
    "key_refused": "The provider refused the organization's key.",
    "model_missing": "The provider does not have the embedding model of this Knowledge Base.",
    "model_changed": "The embedding model has changed. Rebuild this Knowledge Base.",
    "refused": "The provider refused the text.",
    "bad_answer": "The provider returned an answer that LAMB cannot use.",
    "unavailable": "The provider does not answer. Try again later.",
    "missing": "Knowledge Base not found.",
}


class NewKnowledgeBase(KnowledgeBaseCreate):
    passage_bytes: int | None = None


class Sharing(BaseModel):
    is_shared: bool


class Documents(BaseModel):
    library_id: str
    item_ids: list[str] = Field(min_length=1, max_length=operations.MAX_DOCUMENTS)


class Rebuild(BaseModel):
    passage_bytes: int | None = None


def _audit(auth: AuthContext, action: str, kb_id: str, details: dict | None = None) -> None:
    _db.write_audit_log(organization_id=auth.organization["id"], actor_user_id=auth.user["id"],
                        action=f"knowledge_base.{action}", target_type="knowledge_base", target_id=kb_id,
                        details=details)


async def _entry(kb_id: str) -> dict:
    """Its record. The engine says where it is: inside LAMB or on the old KB Server."""
    entry = await run_in_threadpool(_db.get_kb_registry_entry, kb_id)
    if entry is None:
        raise HTTPException(404, "Knowledge base not found")
    return entry


async def _run(action, *args):
    """The engine has no storage while the Library is off or could not start."""
    if not library_settings.ENABLED:
        raise HTTPException(503, "Knowledge Bases need the Library, which is off in this installation")
    try:
        return await run_in_threadpool(action, *args)
    except RuntimeError as error:
        logger.error("Knowledge Base storage is unavailable (%s)", type(error).__name__)
        raise HTTPException(503, "Knowledge Bases are unavailable. Contact the administrator.") from error


def _problem(auth: AuthContext, error: embeddings.EmbeddingError) -> HTTPException:
    service_log.record(auth.organization["id"], "knowledge", error=error,
                       reason="configuration" if error.problem == "not_configured" else None)
    return HTTPException(404 if error.problem == "missing" else 503,
                         PROBLEMS.get(error.problem, "The Knowledge Base could not be searched."))


async def _owned(kb_id: str, auth: AuthContext) -> dict:
    """Only the Knowledge Bases inside LAMB can be changed."""
    auth.require_kb_access(kb_id, level="owner")
    entry = await _entry(kb_id)
    if entry["engine"] != "lamb":
        raise HTTPException(409, legacy.FROZEN)
    return entry


def _summary(entry: dict, owner: bool, count: int | None) -> dict:
    return {"id": entry["kb_id"], "name": entry["kb_name"], "legacy": False,
            "description": (entry["metadata"] or {}).get("description", ""), "document_count": count,
            "is_owner": owner, "can_modify": owner, "is_shared": entry["is_shared"],
            "shared_by": None if owner else entry["owner_name"] or entry["owner_email"],
            "created_at": entry["created_at"], "updated_at": entry["updated_at"]}


async def _listing(found: list[dict], owner: bool, old: dict | None = None, answered: bool = True) -> dict[str, Any]:
    ours = [entry["kb_id"] for entry in found if entry["engine"] == "lamb"]
    counted: dict[str, int] = {}
    if ours:
        try:
            counted = await _run(operations.counts, ours)
        except HTTPException:
            logger.warning("Listing Knowledge Bases without their number of documents")
    rows = [_summary(entry, owner, counted.get(entry["kb_id"])) if entry["engine"] == "lamb"
            else legacy.summary(entry, owner, (old or {}).get(entry["kb_id"])) for entry in found]
    return {"knowledge_bases": rows, **({} if answered else {"kb_server_available": False})}


@router.get("/user")
async def owned_knowledge_bases(auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """The Knowledge Bases of the current user."""
    old, answered = await legacy.owned(auth.user)
    found = await run_in_threadpool(_db.get_owned_kbs, auth.user["id"], auth.organization["id"])
    return await _listing(found, True, old, answered)


@router.get("/shared")
async def shared_knowledge_bases(auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Those that colleagues share with the organization."""
    if not allows_organization_shares(auth):
        return {"knowledge_bases": []}
    return await _listing(
        await run_in_threadpool(_db.get_shared_kbs, auth.user["id"], auth.organization["id"]), False)


@router.post("")
async def create(body: NewKnowledgeBase, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Create an empty Knowledge Base. It keeps its passage size and embedding model until it is rebuilt."""
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Give the Knowledge Base a name")
    try:
        settings = operations.settings_for(embeddings.choose(auth.organization), body.passage_bytes)
    except embeddings.EmbeddingError as error:
        raise HTTPException(409, PROBLEMS[error.problem]) from error
    kb_id, organization = str(uuid.uuid4()), auth.organization["id"]
    await _run(operations.create, kb_id, str(organization), settings)
    if not await run_in_threadpool(lambda: _db.register_kb(
            kb_id, name, auth.user["id"], organization, metadata={"description": body.description}, engine="lamb")):
        await _run(operations.delete_base, kb_id)
        raise HTTPException(500, "The Knowledge Base could not be saved. The error is in the server log.")
    from lamb.teams.workspace import created
    created(auth, kb_id)
    _audit(auth, "create", kb_id, {"name": name})
    return {"kb_id": kb_id, "name": name, "status": "success", "message": "Knowledge base created successfully"}


@router.get("/kb/{kb_id}")
async def details(kb_id: str, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Its settings and its documents, each with its state. One of the old KB Server has files instead."""
    level = auth.require_kb_access(kb_id)
    entry = await _entry(kb_id)
    if entry["engine"] != "lamb":
        return await legacy.details(entry, auth.user, level)
    found = await _run(operations.get, kb_id)
    open_libraries = await run_in_threadpool(
        access.readable, kb_id, [row["library_id"] for row in found["documents"]])
    for row in found["documents"]:
        if row["library_id"] not in open_libraries:
            row.update(status="withdrawn", problem="no_access")
    return {**_summary(entry, level == "owner", len(found["documents"])), **found}


@router.patch("/kb/{kb_id}")
async def update(kb_id: str, body: KnowledgeBaseUpdate,
                 auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Change its name or description."""
    await _owned(kb_id, auth)
    name = None if body.name is None else body.name.strip()
    if name == "" or (name is None and body.description is None):
        raise HTTPException(422, "Give a name or a description")
    if not await run_in_threadpool(_db.describe_kb, kb_id, name, body.description):
        raise HTTPException(503, "The change could not be saved")
    _audit(auth, "update", kb_id)
    return {"kb_id": kb_id, "status": "success", "message": "Knowledge base updated successfully"}


@router.put("/kb/{kb_id}/share")
async def share(kb_id: str, body: Sharing, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Share it with the organization, or stop sharing it. LAMB keeps this for both kinds."""
    auth.require_kb_access(kb_id, level="owner")
    if body.is_shared:
        if not auth.features.get("sharing_enabled", True):
            raise HTTPException(403, "Sharing is not enabled for your organization")
    elif used := await run_in_threadpool(_db.check_kb_used_by_other_users, kb_id, auth.user["id"]):
        names = ", ".join(f"{row['name']} (by {row['owner_name']})" for row in used[:3])
        more = f" and {len(used) - 3} more" if len(used) > 3 else ""
        raise HTTPException(409, f"Colleagues use it in {len(used)} assistant(s): {names}{more}. "
                                 "Ask them to remove it from those assistants first.")
    if not await run_in_threadpool(_db.toggle_kb_sharing, kb_id, body.is_shared):
        raise HTTPException(503, "The change could not be saved")
    _audit(auth, "share" if body.is_shared else "unshare", kb_id)
    return {"kb_id": kb_id, "is_shared": body.is_shared,
            "message": f"KB is now {'shared with organization' if body.is_shared else 'private'}"}


@router.delete("/kb/{kb_id}")
async def delete(kb_id: str, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Delete it and its passages. The documents stay in their Library. The old KB Server deletes its files too."""
    auth.require_kb_access(kb_id, level="owner")
    if (await _entry(kb_id))["engine"] == "lamb":
        await _run(operations.delete_base, kb_id)
    else:
        await legacy.delete(kb_id, auth.user)
    if not await run_in_threadpool(_db.delete_kb_registry_entry, kb_id):
        raise HTTPException(503, "Its passages are deleted, but not its name. Try again.")
    _audit(auth, "delete", kb_id)
    return {"kb_id": kb_id, "status": "success", "message": "Knowledge base deleted successfully"}


@router.post("/kb/{kb_id}/query")
async def query(kb_id: str, body: KnowledgeBaseQuery, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """The passages that an assistant would receive for this question."""
    level = auth.require_kb_access(kb_id)
    top_k = body.plugin_params.get("top_k", 5)
    if type(top_k) is not int or not 1 <= top_k <= 50:
        raise HTTPException(422, "Use top_k from 1 to 50")
    if (await _entry(kb_id))["engine"] != "lamb":
        threshold = body.plugin_params.get("threshold", 0.0)
        if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
            raise HTTPException(422, "Use a threshold from 0 to 1")
        return await legacy.query(kb_id, auth.user, level, body.query_text, top_k, threshold)
    await _run(operations.counts, [kb_id])  # Says so when the storage is unavailable.
    found = await search.search([kb_id], body.query_text, top_k)
    if kb_id in found.problems:
        raise await run_in_threadpool(_problem, auth, found.problems[kb_id])
    return {"status": "success", "kb_id": kb_id, "query": body.query_text, "results": [
        {"similarity": hit.similarity, "data": hit.text, "metadata": hit.metadata()} for hit in found.hits]}


@router.delete("/kb/{kb_id}/files/{file_id}")
async def delete_file(kb_id: str, file_id: str, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Delete a file, with its passages, from a Knowledge Base of the old KB Server."""
    auth.require_kb_access(kb_id, level="owner")
    if (await _entry(kb_id))["engine"] == "lamb":
        raise HTTPException(409, "This Knowledge Base has documents of a Library. Remove the document instead.")
    await legacy.delete_file(kb_id, file_id, auth.user)
    _audit(auth, "delete_file", kb_id, {"file_id": file_id})
    return {"kb_id": kb_id, "file_id": file_id, "status": "success", "message": "File deleted successfully"}


@router.post("/kb/{kb_id}/documents", status_code=202)
async def add_documents(kb_id: str, body: Documents, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Ingest documents of a Library. One still being imported waits, and a failed one is tried again."""
    await _owned(kb_id, auth)
    auth.require_library_access(body.library_id)
    # It answers later with its owner's rights, not with those of whoever adds the document.
    if not await run_in_threadpool(access.readable, kb_id, [body.library_id]):
        raise HTTPException(403, "The owner of this Knowledge Base cannot open that Library")
    found = await _run(operations.add, kb_id, body.item_ids, body.library_id)
    _audit(auth, "add_documents", kb_id, {"library_id": body.library_id, "count": len(set(body.item_ids))})
    return found


@router.delete("/kb/{kb_id}/documents/{item_id}")
async def remove_document(kb_id: str, item_id: str, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Its passages stop answering at once. The document stays in its Library."""
    await _owned(kb_id, auth)
    if not await _run(operations.remove, kb_id, item_id):
        raise HTTPException(404, "Document not found in this Knowledge Base")
    _audit(auth, "remove_document", kb_id, {"item_id": item_id})
    return {"kb_id": kb_id, "item_id": item_id, "status": "success"}


@router.get("/kb/{kb_id}/documents/{item_id}/passages")
async def document_passages(kb_id: str, item_id: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                            auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """How a document was cut, to check what the assistant can find."""
    await _owned(kb_id, auth)
    return await _run(operations.passages, kb_id, item_id, limit, offset)


@router.post("/kb/{kb_id}/rebuild", status_code=202)
async def rebuild(kb_id: str, body: Rebuild, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Prepare it again with the organization's current embedding model. It answers as before until that ends."""
    await _owned(kb_id, auth)
    current = (await _run(operations.get, kb_id))["settings"]
    try:
        settings = operations.settings_for(
            embeddings.choose(auth.organization), body.passage_bytes or current["passage_bytes"])
    except embeddings.EmbeddingError as error:
        raise HTTPException(409, PROBLEMS[error.problem]) from error
    found = await _run(operations.rebuild, kb_id, settings)
    _audit(auth, "rebuild", kb_id)
    return found


@router.delete("/kb/{kb_id}/rebuild")
async def cancel_rebuild(kb_id: str, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Keep the passages in use."""
    await _owned(kb_id, auth)
    if not await _run(operations.cancel_rebuild, kb_id):
        raise HTTPException(404, "No rebuild is running")
    return {"kb_id": kb_id, "status": "success"}
