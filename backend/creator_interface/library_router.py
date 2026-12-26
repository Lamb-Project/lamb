"""Creator Interface routes for library management.

Each endpoint: authenticate -> check access -> call the Library -> update the
Creator catalogue -> audit log -> return response.
"""

import asyncio
import json
import logging
import sqlite3
import uuid
from typing import Any, Dict, Optional
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Path, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from lamb import library_import_limit
from lamb.completions import fixed_document
from lamb.auth_context import allows_organization_shares, AuthContext, get_auth_context
from lamb.database_manager import LambDatabaseManager, LibraryStoreError

from .library_service import LibraryService
from lamb.library.operations import converter
from .team_access import team_request

logger = logging.getLogger(__name__)

MAX_UPLOAD_SIZE = 500 * 1024 * 1024  # 500 MB


class LibraryCreate(BaseModel):
    name: str
    description: str = ""

class LibraryUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None

class ItemCorrection(BaseModel):
    title: Optional[str] = None
    # By the name of the figure. Empty leaves it out, null brings back the description of the import.
    figures: Optional[Dict[str, Optional[str]]] = None
    # What the document is about. Empty takes it away.
    summary: Optional[str] = None

class LibraryShareToggle(BaseModel):
    is_shared: bool

class URLImportRequest(BaseModel):
    url: str
    plugin_name: str = "url_import"
    title: Optional[str] = None
    plugin_params: Optional[Dict[str, Any]] = None

class YouTubeImportRequest(BaseModel):
    video_url: str
    language: str = "en"
    title: Optional[str] = None
    plugin_name: str = "youtube_transcript_import"


router = APIRouter()
_client = LibraryService()
_db = LambDatabaseManager()


def _audit(auth: AuthContext, action: str, target_type: str, target_id: str,
           details: dict = None):
    """Write an audit log entry for the current user's action."""
    if action == "library.create":
        from lamb.teams.workspace import created
        created(auth, target_id)
    return _db.write_audit_log(
        organization_id=auth.organization.get("id"),
        actor_user_id=auth.user.get("id"),
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=details,
    )


async def _admit_import(auth: AuthContext, endpoint: str) -> None:
    if auth.is_system_admin:
        return
    user_id = auth.user["id"]
    org_id = auth.organization["id"]
    try:
        wait = await asyncio.to_thread(library_import_limit.reserve, _db, user_id, org_id)
    except sqlite3.Error as exc:
        logger.error("Unable to record Library import usage")
        raise HTTPException(status_code=503, detail="Library imports are temporarily unavailable.") from exc
    if wait:
        logger.warning("Library import limit user=%s org=%s endpoint=%s retry_seconds=%s",
                       user_id, org_id, endpoint, wait)
        raise HTTPException(
            status_code=429,
            detail=f"Library import limit reached. Retry in {wait} seconds.",
            headers={"Retry-After": str(wait), "X-LAMB-Error": "library_import_limit"},
        )


# ------------------------------------------------------------------
# Static routes MUST be registered before parameterized /{library_id}
# to prevent FastAPI from matching "plugins" or "import" as a library_id.
# ------------------------------------------------------------------


@router.get("/plugins")
async def list_plugins(
    auth: AuthContext = Depends(get_auth_context),
):
    """List available import plugins (filtered by org config)."""
    return await _client.get_plugins(creator_user=auth.user)


@router.post("/import")
async def import_library(
    file: UploadFile = File(...),
    auth: AuthContext = Depends(get_auth_context),
):
    """Import a library from a ZIP file."""
    org_id = auth.organization.get("id")
    await _admit_import(auth, "import")
    result = await _client.import_library_zip(org_id, file)

    new_lib_id = result.get("library_id")
    if new_lib_id:
        _db.create_library(
            library_id=new_lib_id,
            name=result.get("library_name", "Imported Library"),
            owner_user_id=auth.user.get("id"),
            organization_id=org_id,
        )
        _audit(auth, "library.create", "library", new_lib_id, {"source": "zip_import"})

    return result


# ------------------------------------------------------------------
# Library CRUD
# ------------------------------------------------------------------


@router.post("")
async def create_library(
    body: LibraryCreate,
    auth: AuthContext = Depends(get_auth_context),
):
    """Create a new library in the current organization.

    The LAMB row is created with ``status='provisional'`` so that if the
    process crashes before the Library has its record, the row
    won't appear in user listings.  On success the status is promoted to
    ``'active'``; on failure the provisional row is removed.
    """
    library_id = str(uuid.uuid4())
    org_id = auth.organization.get("id")

    try:
        result = _db.create_library(
            library_id=library_id,
            name=body.name,
            owner_user_id=auth.user.get("id"),
            organization_id=org_id,
            description=body.description,
            status="provisional",
        )
    except LibraryStoreError:
        # Details are in the server log; the client must not look for a name conflict (#466).
        raise HTTPException(status_code=500, detail="The library could not be saved in the LAMB database. The error is in the server log.")
    if not result:
        raise HTTPException(status_code=409, detail="Library name already taken in this organization.")

    try:
        await _client.create_library(
            library_id=library_id,
            organization_id=org_id,
            name=body.name,
        )
    except Exception as e:
        _db.delete_library(library_id)
        detail = e.detail if isinstance(e, HTTPException) else "The library could not be created."
        raise HTTPException(status_code=e.status_code if isinstance(e, HTTPException) else 500, detail=detail) from e

    _db.update_library_status(library_id, "active")
    _audit(auth, "library.create", "library", library_id, {"name": body.name})
    return _db.get_library(library_id)


@router.get("")
async def list_libraries(
    auth: AuthContext = Depends(get_auth_context),
):
    """List libraries accessible to the current user (owned + shared)."""
    uid = auth.user["id"]
    libraries = _db.get_accessible_libraries(user_id=uid, organization_id=auth.organization["id"])
    if not allows_organization_shares(auth):
        libraries = [item for item in libraries if item["owner_user_id"] == uid]
    for item in libraries:
        item["is_owner"] = item["owner_user_id"] == uid
    return {"libraries": libraries}


@router.get("/{library_id}")
async def get_library(
    library_id: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Get library details."""
    auth.require_library_access(library_id, level="any")
    entry = _db.get_library(library_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Library not found")

    try:
        entry["item_count"] = (await _client.get_library(library_id))["item_count"]
    except HTTPException as e:
        if e.status_code == 503:
            # Say so, instead of 200 with degraded data (#350).
            raise HTTPException(status_code=503, detail=e.detail, headers={"Retry-After": "30"}) from e
        logger.warning("No item count for library %s: %s", library_id, e.detail)
        entry["item_count"] = None

    entry["is_owner"] = entry.get("owner_user_id") == auth.user.get("id")
    return entry


@router.put("/{library_id}")
async def update_library(
    library_id: str,
    body: LibraryUpdate,
    auth: AuthContext = Depends(get_auth_context),
):
    """Update library name and/or description."""
    auth.require_library_access(library_id, level="owner")
    if body.name is None and body.description is None:
        raise HTTPException(status_code=400, detail="Nothing to update.")
    success = _db.update_library(library_id, name=body.name, description=body.description)
    if not success:
        raise HTTPException(status_code=404, detail="Library not found")
    _audit(auth, "library.update", "library", library_id)
    return _db.get_library(library_id)


def _ticket(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    try:
        ticket = uuid.UUID(value)
    except ValueError:
        return None
    return value if str(ticket) == value else None


def _removal(auth: AuthContext, result: dict, target_type: str, target_id: str) -> dict:
    """Creator access has ended. Report outstanding file work separately."""
    action = "library.delete" if target_type == "library" else "library.delete_item"
    label = "Library" if target_type == "library" else "Item"
    if not result or result.get("cleanup_status") in (None, "complete"):
        _audit(auth, action, target_type, target_id)
        return {"message": f"{label} {target_id} deleted."}
    ticket = _ticket(result.get("cleanup_id"))
    receipt = _audit(auth, action, target_type, target_id, {"cleanup_id": ticket})
    response = {
        "message": f"{label} {target_id} removed. File cleanup pending.",
        "cleanup_status": "pending",
    }
    if ticket and receipt:
        response["cleanup_receipt"] = receipt
    return response


def _cleanup_ticket(receipt: int, auth: AuthContext) -> Optional[str]:
    # The target no longer exists. Require the exact Creator and organization
    # recorded when the original owner-only deletion was authorized.
    connection = _db.get_connection()
    if connection is None:
        raise HTTPException(status_code=503, detail="File cleanup status unavailable.")
    try:
        row = connection.execute(f"""
            SELECT details FROM {_db.table_prefix}audit_log
            WHERE id=? AND actor_user_id=? AND organization_id=?
            AND action IN ('library.delete', 'library.delete_item')
        """, (receipt, auth.user["id"], auth.organization["id"])).fetchone()
        if row:
            details = json.loads(row[0] or "{}")
            if isinstance(details, dict):
                return _ticket(details.get("cleanup_id"))
    except (ValueError, TypeError):
        return None
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="File cleanup status unavailable.") from exc
    finally:
        connection.close()
    return None


@router.get("/cleanup/{receipt}")
async def cleanup_status(
    receipt: int = Path(..., gt=0, le=2**63 - 1),
    auth: AuthContext = Depends(get_auth_context),
):
    """Check a removal without retaining access to the deleted library."""
    ticket = await asyncio.to_thread(_cleanup_ticket, receipt, auth)
    if not ticket:
        raise HTTPException(status_code=404, detail="File cleanup receipt not found.")
    try:
        result = await _client.get_cleanup_status(ticket)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="File cleanup receipt not found.") from exc
        raise HTTPException(status_code=503, detail="File cleanup status unavailable.") from exc
    return {"status": result["status"]}


@router.get("/{library_id}/uses")
async def library_uses(library_id: str, item_id: Optional[str] = Query(None, max_length=64),
                       auth: AuthContext = Depends(get_auth_context)):
    """What loses content if this Library, or one of its documents, is deleted: Knowledge Bases, and the
    assistants that always receive the document, which stop answering."""
    auth.require_library_access(library_id, level="owner")
    used = await _client.used_by(library_id, item_id)

    def named():
        visible = [kb_id for kb_id in used if auth.can_access_kb(kb_id) != "none"]
        return [_db.get_kb_registry_entry(kb_id)["kb_name"] for kb_id in visible]

    names = await asyncio.to_thread(named)
    items = [item_id] if item_id else await _client.item_ids(library_id)
    assistants = await asyncio.to_thread(fixed_document.used_by, items)
    own = [row["name"] for row in assistants if row["owner"] == auth.user["email"]]
    # What belongs to a colleague stays unnamed.
    return {"knowledge_bases": sorted(names), "others": len(used) - len(names),
            "assistants": sorted(own), "other_assistants": len(assistants) - len(own)}


@router.delete("/{library_id}")
async def delete_library(
    library_id: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Delete a library and all its content.

    Deletes the content first, then the Creator catalogue row. If the content
    cannot be removed, the row is preserved so the user can retry. Content that
    is already gone is tolerated.
    """
    auth.require_library_access(library_id, level="owner")

    result = {}
    try:
        result = await _client.delete_library(library_id)
    except HTTPException as e:
        if e.status_code == 404:
            pass
        else:
            raise

    if not _db.delete_library(library_id):
        raise HTTPException(status_code=503, detail="Could not update the library list. Retry deletion.")
    return _removal(auth, result, "library", library_id)


@router.put("/{library_id}/share")
async def toggle_sharing(
    library_id: str,
    body: LibraryShareToggle,
    auth: AuthContext = Depends(get_auth_context),
):
    """Enable or disable organization-wide sharing."""
    auth.require_library_access(library_id, level="owner")
    _db.toggle_library_sharing(library_id, body.is_shared)
    action = "library.share" if body.is_shared else "library.unshare"
    _audit(auth, action, "library", library_id)
    state = "shared with organization" if body.is_shared else "private"
    return {"library_id": library_id, "is_shared": body.is_shared, "message": f"Library is now {state}."}


# ------------------------------------------------------------------
# Content importing
# ------------------------------------------------------------------


@router.post("/{library_id}/upload")
async def upload_file(
    library_id: str,
    file: UploadFile = File(...),
    plugin_name: str = Form(None),
    title: str = Form(None),
    source_url: Optional[str] = Form(None, max_length=2048, pattern=r"^https?://\S+$"),
    auth: AuthContext = Depends(get_auth_context),
):
    """Upload a file for import into the library.

    ``source_url`` is the page the file comes from, such as a Moodle activity.

    A file already there with the same import settings returns its item with
    ``already_present``. If its import failed, it is tried again.
    """
    if file.size is not None and file.size > MAX_UPLOAD_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds maximum upload size of {MAX_UPLOAD_SIZE // (1024 * 1024)} MB.",
        )

    auth.require_library_access(library_id, level="any")
    entry = _db.get_library(library_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Library not found")

    await _admit_import(auth, "upload")
    return await store_file(auth, entry, file, plugin_name or converter(file.filename),
                            title or file.filename or "Untitled", source_url)


async def store_file(auth: AuthContext, library: dict, file: UploadFile, plugin_name: str, title: str,
                     source_url: Optional[str] = None) -> dict:
    """Queue a file and list it in the Creator catalogue. Check access and limits before calling this."""
    result = await _client.import_file(
        library_id=library["id"],
        file=file,
        plugin_name=plugin_name,
        title=title,
        creator_user=auth.user,
        source_url=source_url,
    )

    item_id = result.get("item_id")
    if item_id and _db.get_library_item(item_id):
        # The same document again: the item keeps its ID, title and first uploader.
        if result.get("retried"):
            _db.update_library_item_status(item_id, "pending")
            _audit(auth, "library.retry", "library_item", item_id, {"filename": file.filename})
    elif item_id:
        _db.register_library_item(
            item_id=item_id,
            library_id=library["id"],
            organization_id=library["organization_id"],
            title=result.get("title") or title,
            source_type="file",
            import_plugin=plugin_name,
            uploader_user_id=auth.user.get("id"),
            original_filename=file.filename,
            content_type=file.content_type,
        )
        _audit(auth, "library.upload", "library_item", item_id, {
            "filename": file.filename,
            "plugin": plugin_name,
        })

    return result


@router.post("/{library_id}/import-url")
async def import_url(
    library_id: str,
    body: URLImportRequest,
    auth: AuthContext = Depends(get_auth_context),
):
    """Import content from a URL."""
    auth.require_library_access(library_id, level="any")
    entry = _db.get_library(library_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Library not found")

    await _admit_import(auth, "import-url")
    result = await _client.import_url(
        library_id=library_id,
        url=body.url,
        plugin_name=body.plugin_name,
        title=body.title or body.url,
        plugin_params=body.plugin_params,
        creator_user=auth.user,
    )

    item_id = result.get("item_id")
    if item_id:
        _db.register_library_item(
            item_id=item_id,
            library_id=library_id,
            organization_id=entry["organization_id"],
            title=body.title or body.url,
            source_type="url",
            import_plugin=body.plugin_name,
            uploader_user_id=auth.user.get("id"),
            source_url=body.url,
        )
        _audit(auth, "library.upload", "library_item", item_id, {
            "url": body.url,
            "plugin": body.plugin_name,
        })

    return result


@router.post("/{library_id}/import-youtube")
async def import_youtube(
    library_id: str,
    body: YouTubeImportRequest,
    auth: AuthContext = Depends(get_auth_context),
):
    """Import a YouTube video transcript."""
    auth.require_library_access(library_id, level="any")
    entry = _db.get_library(library_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Library not found")

    await _admit_import(auth, "import-youtube")
    result = await _client.import_youtube(
        library_id=library_id,
        video_url=body.video_url,
        plugin_name=body.plugin_name,
        title=body.title or body.video_url,
        language=body.language,
        creator_user=auth.user,
    )

    item_id = result.get("item_id")
    if item_id:
        _db.register_library_item(
            item_id=item_id,
            library_id=library_id,
            organization_id=entry["organization_id"],
            title=body.title or body.video_url,
            source_type="youtube",
            import_plugin=body.plugin_name,
            uploader_user_id=auth.user.get("id"),
            source_url=body.video_url,
        )
        _audit(auth, "library.upload", "library_item", item_id, {
            "video_url": body.video_url,
            "language": body.language,
        })

    return result


# ------------------------------------------------------------------
# Content items
# ------------------------------------------------------------------


@router.get("/{library_id}/items")
async def list_items(
    library_id: str,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: Optional[str] = Query(None),
    auth: AuthContext = Depends(get_auth_context),
):
    """List imported items in a library."""
    auth.require_library_access(library_id, level="any")
    params = {"limit": limit, "offset": offset}
    if status:
        params["status"] = status
    return await _client.get_items(library_id, **params)


@router.get("/{library_id}/items/{item_id}")
async def get_item(
    library_id: str,
    item_id: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Get details of an imported item."""
    auth.require_library_access(library_id, level="any")
    result = await _client.get_item(library_id, item_id)

    lm_status = result.get("status")
    lamb_item = _db.get_library_item(item_id)
    if lamb_item and lamb_item.get("status") != lm_status:
        _db.update_library_item_status(item_id, lm_status, result.get("metadata"))

    result["summary_service"] = await _client.summary_service(auth.organization["id"])
    return result


@router.get("/{library_id}/items/{item_id}/status")
async def get_item_status(
    library_id: str,
    item_id: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Get the import status for an item."""
    auth.require_library_access(library_id, level="any")
    result = await _client.get_item_status(library_id, item_id)

    lm_status = result.get("status")
    lamb_item = _db.get_library_item(item_id)
    if lamb_item and lamb_item.get("status") != lm_status:
        _db.update_library_item_status(item_id, lm_status)

    return result


@router.get("/{library_id}/items/{item_id}/figures")
async def list_figures(library_id: str, item_id: str, auth: AuthContext = Depends(get_auth_context)):
    """The pictures in the text of a document, with the description that an assistant reads for each one."""
    auth.require_library_access(library_id, level="any")
    return await _client.list_figures(library_id, item_id)


@router.post("/{library_id}/items/{item_id}/figures/{name}/description")
async def describe_figure(library_id: str, item_id: str, name: str, auth: AuthContext = Depends(get_auth_context)):
    """Send one figure to the organization's model for figures and return the description it suggests. Nothing is saved."""
    auth.require_library_access(library_id, level="owner")
    result = await _client.describe_figure(library_id, item_id, name)
    _audit(auth, "library.describe_figure", "library_item", item_id, {"figure": name})
    return result


@router.put("/{library_id}/items/{item_id}")
async def correct_item(library_id: str, item_id: str, body: ItemCorrection,
                       auth: AuthContext = Depends(get_auth_context)):
    """Correct the title of a document, its summary or the descriptions of its figures. The original file does not change."""
    auth.require_library_access(library_id, level="owner")
    result = await _client.correct_item(library_id, item_id, body.title, body.figures, body.summary)
    _audit(auth, "library.correct_item", "library_item", item_id,
           {"title": body.title is not None, "summary": body.summary is not None, "figures": sorted(body.figures or {})})
    return result


@router.post("/{library_id}/items/{item_id}/summary", status_code=202)
async def summarize(library_id: str, item_id: str, auth: AuthContext = Depends(get_auth_context)):
    """Ask the organization's fast model for a summary of the document. It replaces the earlier one."""
    auth.require_library_access(library_id, level="owner")
    result = await _client.summarize(library_id, item_id)
    _audit(auth, "library.summarize_item", "library_item", item_id)
    return result


@router.delete("/{library_id}/items/{item_id}")
async def delete_item(
    library_id: str,
    item_id: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Delete an imported item."""
    auth.require_library_access(library_id, level="owner")
    result = await _client.delete_item(library_id, item_id)
    _db.delete_library_item(item_id)
    return _removal(auth, result, "library_item", item_id)


# ------------------------------------------------------------------
# Import config
# ------------------------------------------------------------------


@router.get("/{library_id}/import-config")
async def get_import_config(
    library_id: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Get a library's import configuration."""
    auth.require_library_access(library_id, level="any")
    return await _client.get_import_config(library_id)


@router.put("/{library_id}/import-config")
async def update_import_config(
    library_id: str,
    config: Dict[str, Any] = Body(...),
    auth: AuthContext = Depends(get_auth_context),
):
    """Update a library's import configuration."""
    auth.require_library_access(library_id, level="owner")
    result = await _client.update_import_config(library_id, config)
    _audit(auth, "library.update_config", "library", library_id)
    return result


# ------------------------------------------------------------------
# Export
# ------------------------------------------------------------------


@router.get("/{library_id}/export")
async def export_library(
    library_id: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Export a library as a ZIP file."""
    auth.require_library_access(library_id, level="any")
    archive = await _client.export_library(library_id)

    entry = _db.get_library(library_id)
    name = entry.get("name", "library") if entry else "library"

    return Response(
        content=archive.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename=\"library.zip\"; filename*=UTF-8''{quote(name + '.zip', safe='')}"},
    )


# ======================================================================
# Permalinks — mounted at /docs/ on the main app (not /creator/)
# ======================================================================

# Outside /creator, so it admits Team sessions itself.
permalink_proxy_router = APIRouter(dependencies=[Depends(team_request)])


@permalink_proxy_router.get("/docs/{org_id}/{library_id}/{item_id}/{subpath:path}")
async def permalink_proxy(
    org_id: str,
    library_id: str,
    item_id: str,
    subpath: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Serve the content a permalink names to those with access to its Library."""
    user_org_id = auth.organization.get("id")
    try:
        if int(org_id) != user_org_id:
            raise HTTPException(status_code=404, detail="Not found")
    except (ValueError, TypeError):
        raise HTTPException(status_code=404, detail="Not found")

    auth.require_library_access(library_id, level="any")

    entry = _db.get_library(library_id)
    if not entry or entry["organization_id"] != int(org_id):
        raise HTTPException(status_code=404, detail="Not found")

    return await _client.read(library_id, item_id, subpath)
