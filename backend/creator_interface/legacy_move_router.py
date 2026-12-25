"""Move an assistant from the old KB Server, or from a single file, to a Knowledge Base inside LAMB (#665).

1. Prepare. Its files are copied to a Library and a new Knowledge Base is built from
   them. Nothing changes for the students. Each call copies for a while, so call it
   again until no file is waiting.
2. Switch. The same assistant searches the new Knowledge Base.
3. Go back. It uses the old source again.

Only the owner of a Knowledge Base copies it. The new one is shared like the old one,
so nobody receives a copy of a colleague's files. LAMB 1.2 removes this file.
"""
from pathlib import Path
import re
from tempfile import SpooledTemporaryFile
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from lamb import legacy_moves as moves, uploaded_files
from lamb.auth_context import AuthContext, get_auth_context
from lamb.database_manager import LambDatabaseManager
from lamb.document_provenance import single_provenance
from lamb.knowledge import operations
from lamb.library.settings import MAX_UPLOAD_SIZE_BYTES
from lamb.reference_files import PICTURES
from lamb.services.assistant_config_rules import parsed_metadata
from lamb.services.rag_collections import RagCollectionsError, resolve_for_user

from . import knowledge_router as knowledge, legacy_knowledge as legacy, library_router as libraries

router = APIRouter(tags=["Move from 0.x"])
_db = LambDatabaseManager()
SECONDS = 25
WAITING = ("waiting", "importing", "pending")
PLUGINS = {**dict.fromkeys(("txt", "md", "html"), "simple_import"),
           **dict.fromkeys(("pdf", "pptx", "docx", "xlsx", "xls", "csv", "xml", "epub"), "markitdown_import")}


class Switch(BaseModel):
    accept_missing: bool = False


# --- Copying ---


async def _targets(move: dict | None) -> tuple[dict | None, dict | None]:
    """The new Knowledge Base and its Library, unless the teacher has deleted them."""
    if not move or not move["kb_id"]:
        return None, None
    return (await run_in_threadpool(_db.get_kb_registry_entry, move["kb_id"]),
            await run_in_threadpool(_db.get_library, move["library_id"]))


async def _new_library(auth: AuthContext, name: str) -> str:
    for number in range(1, 10):
        try:
            made = await libraries.create_library(
                libraries.LibraryCreate(name=name if number == 1 else f"{name} ({number})"), auth)
            return made["id"]
        except HTTPException as error:
            # Names of Libraries are unique in an organization.
            if error.status_code != 409 or number == 9:
                raise


async def _begin(auth: AuthContext, kind: str, key: int, name: str, description: str, shared: bool) -> dict:
    """The record of this move, with a new Knowledge Base and Library if it has none."""
    move = await run_in_threadpool(moves.find, kind, key)
    if all(await _targets(move)):
        return move
    kb_id = (await knowledge.create(knowledge.NewKnowledgeBase(name=name, description=description), auth))["kb_id"]
    library_id = None
    try:
        library_id = await _new_library(auth, name)
        if shared:
            await run_in_threadpool(_db.toggle_kb_sharing, kb_id, True)
        settled = await run_in_threadpool(moves.settle, kind, key, move, kb_id, library_id)
    except Exception:
        await _discard(auth, kb_id, library_id)
        raise
    if settled["kb_id"] != kb_id:  # Another request was faster.
        await _discard(auth, kb_id, library_id)
    return settled


async def _discard(auth: AuthContext, kb_id: str, library_id: str | None) -> None:
    await knowledge.delete(kb_id, auth)
    if library_id:
        await libraries.delete_library(library_id, auth)


async def _copy(auth: AuthContext, move: dict, rows: list[dict], fetch) -> None:
    """Copy files for a while. Those that failed before are tried again when no other is waiting."""
    _, library = await _targets(move)
    waiting = [row for row in rows if row["status"] == "waiting"]
    until = time.monotonic() + SECONDS
    for row in waiting or [row for row in rows if row["status"] == "failed"]:
        if time.monotonic() > until:
            break
        try:
            with SpooledTemporaryFile(max_size=8 * 1024 * 1024) as target:
                name, note, source_url = await fetch(row["id"], target)
                target.seek(0)
                item = await libraries.store_file(
                    auth, library, UploadFile(file=target, filename=name),
                    PLUGINS[Path(name).suffix.lower().lstrip(".")], row["filename"][:500], source_url)
            result = {"item_id": item["item_id"], "note": note}
            await run_in_threadpool(operations.add, move["kb_id"], [item["item_id"]], library["id"])
        except HTTPException as error:
            if error.status_code >= 500:  # A server is down. The file may be fine.
                raise
            result = {"problem": str(error.detail)}
        await run_in_threadpool(moves.record, move["id"], row["id"], result)


async def _files(move: dict | None, rows: list[dict]) -> dict[str, Any]:
    """Each old file with the state of its copy."""
    base, library = await _targets(move)
    here = base is not None and library is not None
    documents = {row["item_id"]: row for row in (await knowledge._run(operations.get, move["kb_id"]))["documents"]
                 } if here else {}
    for row in rows:
        done = move["files"].get(row["id"]) if here else None
        copy = documents.get(done.get("item_id")) if done else None
        if row["status"] == "left_out":
            continue
        if done and "problem" in done:
            row.update(status="failed", problem=done["problem"])
        elif done and copy is None:  # The teacher removed it from the new one.
            row.update(status="left_out")
        elif copy is None:
            row.update(status="waiting")
        else:
            row.update(status=copy["status"], problem=copy["problem"], note=done["note"], item_id=copy["item_id"])
    wanted = [row["status"] for row in rows if row["status"] != "left_out"]
    return {"new_kb_id": move["kb_id"] if here else None, "library_id": move["library_id"] if here else None,
            "files": rows, "waiting": sum(status in WAITING for status in wanted),
            "to_copy": wanted.count("waiting"), "ready": wanted.count("ready"),
            "failed": sum(status not in (*WAITING, "ready") for status in wanted)}


# --- A Knowledge Base ---


def _title(row: dict) -> str:
    params = row.get("plugin_params") if isinstance(row.get("plugin_params"), dict) else {}
    return str(params.get("video_url") or row.get("original_filename") or f"file {row['id']}")


def _address(row: dict) -> str | None:
    params = row.get("plugin_params") if isinstance(row.get("plugin_params"), dict) else {}
    found = params.get("video_url") or (row.get("file_url") if row.get("plugin_name") == "url_ingest" else None)
    return found if isinstance(found, str) and re.fullmatch(r"https?://\S{1,2000}", found) else None


async def _old_files(entry: dict, user: dict) -> tuple[list[dict], dict[str, dict]]:
    """What to copy. An import that never ended there gave the assistant nothing."""
    found = {str(row["id"]): row for row in await legacy.files(entry["kb_id"], user) if row.get("status") != "deleted"}
    return [{"id": key, "filename": _title(row), "status": "waiting" if row.get("status") == "completed" else "left_out",
             "problem": None} for key, row in found.items()], found


async def _own(kb_id: str, auth: AuthContext) -> dict:
    auth.require_kb_access(kb_id)
    entry = await knowledge._entry(kb_id)
    if entry["engine"] == "lamb":
        raise HTTPException(409, "This Knowledge Base is already inside LAMB")
    if entry["owner_user_id"] != auth.user["id"]:
        raise HTTPException(403, f"Only its owner can move it: {entry['owner_name'] or entry['owner_email']}")
    return entry


async def _base_state(entry: dict, auth: AuthContext) -> dict[str, Any]:
    rows, _ = await _old_files(entry, auth.user)
    return {"id": entry["kb_id"], "name": entry["kb_name"],
            **await _files(await run_in_threadpool(moves.find, "kb", entry["id"]), rows)}


async def _prepare_base(entry: dict, auth: AuthContext) -> dict[str, Any]:
    rows, found = await _old_files(entry, auth.user)
    if not any(row["status"] == "waiting" for row in rows):
        raise HTTPException(409, "This Knowledge Base has no files to copy")
    old = await legacy._collection(auth.user, entry["kb_id"], "owner")
    move = await _begin(auth, "kb", entry["id"], entry["kb_name"], str(old.get("description") or ""), entry["is_shared"])

    async def fetch(key, target):
        row = found[key]
        name = Path(str(row.get("original_filename") or "")).name
        params = row.get("plugin_params") if isinstance(row.get("plugin_params"), dict) else {}
        notes = ["citation"] if params.get("citation") else []
        if (row.get("plugin_name") not in ("url_ingest", "youtube_transcript_ingest")
                and Path(name).suffix.lower().lstrip(".") in PLUGINS
                and await legacy.original(row, auth.user, target, MAX_UPLOAD_SIZE_BYTES)):
            return name, notes, _address(row)
        target.seek(0)
        target.truncate()
        text = await legacy.saved_text(row, auth.user)
        if not text.strip():
            raise HTTPException(422, "The old KB Server has neither the file nor its text")
        target.write(text.encode())
        return f"file-{key}.md", ["saved_text", *notes], _address(row)

    await _copy(auth, move, (await _files(move, rows))["files"], fetch)
    return await _base_state(entry, auth)


@router.get("/knowledgebases/kb/{kb_id}/move")
async def base_move(kb_id: str, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """The files of an old Knowledge Base and the state of their copies."""
    return await _base_state(await _own(kb_id, auth), auth)


@router.post("/knowledgebases/kb/{kb_id}/move")
async def move_base(kb_id: str, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Copy its files to a Library and build a new Knowledge Base. Repeat while ``to_copy`` is above zero."""
    return await _prepare_base(await _own(kb_id, auth), auth)


# --- An assistant ---


async def _assistant(assistant_id: int, auth: AuthContext):
    from lamb.services.assistant_service import AssistantService

    auth.require_assistant_access(assistant_id, level="owner")
    found = await run_in_threadpool(AssistantService().get_assistant_by_id, assistant_id)
    if found is None:
        raise HTTPException(404, "Assistant not found")
    if found.owner != auth.user["email"]:
        raise HTTPException(403, "Only the owner of the assistant can move it")
    return found, parsed_metadata(found.api_callback)


def _old_sources(assistant, metadata: dict) -> list[str]:
    """Names and IDs it searches on the old server. A new Knowledge Base is never one of them."""
    if metadata.get("rag_processor") not in ("simple_rag", "context_aware_rag", "hierarchical_rag"):
        return []
    entries = [entry.strip() for entry in (assistant.RAG_collections or "").split(",") if entry.strip()]
    engines = _db.get_kb_engines(entries) if entries else {}
    return [] if "lamb" in engines.values() else entries


async def _state(assistant, metadata: dict, auth: AuthContext) -> dict[str, Any]:
    old = await run_in_threadpool(_old_sources, assistant, metadata)
    sources = []
    for kb_id in old:
        entry = await run_in_threadpool(_db.get_kb_registry_entry, kb_id)
        if entry is None or auth.can_access_kb(kb_id) == "none":
            sources.append({"kind": "kb", "id": kb_id, "name": entry["kb_name"] if entry else kb_id, "problem": "missing"})
        elif entry["owner_user_id"] == auth.user["id"]:
            sources.append({"kind": "kb", "problem": None, **await _base_state(entry, auth)})
        else:
            sources.append({"kind": "kb", "id": kb_id, "name": entry["kb_name"],
                            **await _colleague(entry)})
    if metadata.get("rag_processor") == "single_file_rag":
        sources.append(await _file_state(assistant, metadata))
    own = await run_in_threadpool(moves.find, "assistant", assistant.id)
    usable = [row for row in sources if row["problem"] is None]
    return {"assistant_id": assistant.id, "legacy": bool(sources), "sources": sources,
            "to_copy": sum(row.get("to_copy", 0) for row in sources),
            "can_switch": bool(usable) and all(row["ready"] and not row["waiting"] for row in usable)
            and not any(row["problem"] == "colleague" for row in sources),
            "missing": any(row["problem"] or row.get("failed") for row in sources),
            "can_go_back": bool(own and own["previous"])}


async def _colleague(entry: dict) -> dict[str, Any]:
    """A shared one. Its owner moves it, and then this assistant can use the new one."""
    base, library = await _targets(await run_in_threadpool(moves.find, "kb", entry["id"]))
    documents = (await knowledge._run(operations.get, base["kb_id"]))["documents"] if base and library else []
    states = [row["status"] for row in documents]
    usable = bool(base and base["is_shared"] and "ready" in states)
    return {"owner_name": entry["owner_name"] or entry["owner_email"], "problem": None if usable else "colleague",
            "new_kb_id": base["kb_id"] if usable else None, "waiting": sum(state in WAITING for state in states),
            "ready": states.count("ready"), "failed": sum(state not in (*WAITING, "ready") for state in states)}


async def _file_state(assistant, metadata: dict) -> dict[str, Any]:
    reference = str(metadata.get("file_path") or "")
    name = Path(reference).name
    source = {"kind": "file", "id": reference, "name": name, "problem": None}
    try:
        await run_in_threadpool(uploaded_files.document_for_owner, reference, assistant.owner)
    except (ValueError, HTTPException):
        return {**source, "problem": "missing"}
    if Path(name).suffix.lower() in PICTURES:
        return {**source, "problem": "picture"}
    row = {"id": moves.SINGLE, "filename": name, "status": "waiting", "problem": None}
    return {**source, **await _files(await run_in_threadpool(moves.find, "assistant", assistant.id), [row])}


async def _prepare_file(assistant, metadata: dict, auth: AuthContext) -> None:
    state = await _file_state(assistant, metadata)
    if state["problem"]:
        return
    name = re.sub(r"^\d+_", "", assistant.name)
    move = await _begin(auth, "assistant", assistant.id, name, "", False)

    async def fetch(_, target):
        path = await run_in_threadpool(uploaded_files.document_for_owner, state["id"], assistant.owner)
        content = await run_in_threadpool(path.read_bytes)
        target.write(content)
        known = path.suffix.lower().lstrip(".") in PLUGINS
        try:
            source = single_provenance(state["id"], None if state["id"].split("/")[1] == "sources" else content.decode())
        except UnicodeDecodeError:
            source = {}
        address = source.get("source_url")
        return path.name if known else path.name + ".md", [], address if isinstance(address, str) else None

    await _copy(auth, move, (await _files(move, state["files"]))["files"], fetch)


@router.get("/assistant/{assistant_id}/move")
async def assistant_move(assistant_id: int, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """What it uses from 0.x, the state of the copies, and whether it can switch or go back."""
    return await _state(*await _assistant(assistant_id, auth), auth)


@router.post("/assistant/{assistant_id}/move/prepare")
async def prepare(assistant_id: int, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """Copy its files and build the new Knowledge Bases. Repeat while ``to_copy`` is above zero."""
    assistant, metadata = await _assistant(assistant_id, auth)
    before = await _state(assistant, metadata, auth)
    if not before["legacy"]:
        raise HTTPException(409, "This assistant uses nothing from the old KB Server and no single file")
    until = time.monotonic() + SECONDS
    for source in before["sources"]:
        if time.monotonic() > until:
            break
        if source["kind"] == "file":
            await _prepare_file(assistant, metadata, auth)
        elif "files" in source and any(row["status"] != "left_out" for row in source["files"]):
            if source["to_copy"] or source["failed"] or not source["new_kb_id"]:
                await _prepare_base(await _own(source["id"], auth), auth)
    return await _state(assistant, metadata, auth)


@router.post("/assistant/{assistant_id}/move/switch")
async def switch(assistant_id: int, body: Switch, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """The same assistant, with its links and its chats, searches the new Knowledge Bases from now on."""
    assistant, metadata = await _assistant(assistant_id, auth)
    state = await _state(assistant, metadata, auth)
    if not state["legacy"]:
        raise HTTPException(409, "This assistant uses nothing from the old KB Server and no single file")
    if not state["can_switch"]:
        raise HTTPException(409, "Its new Knowledge Bases are not ready")
    if state["missing"] and not body.accept_missing:
        raise HTTPException(409, "Some files could not be moved. Check them, or accept to continue without them.")
    wanted = [row["new_kb_id"] for row in state["sources"] if row["problem"] is None]
    try:
        await run_in_threadpool(resolve_for_user, ",".join(wanted), auth.user["id"], auth.organization["id"])
    except RagCollectionsError as error:
        raise HTTPException(409, "A new Knowledge Base is no longer shared with you") from error
    if not await run_in_threadpool(moves.switch, assistant_id, assistant, wanted):
        raise HTTPException(409, "The assistant has just changed. Try again.")
    _audit(auth, "move", assistant_id, {"knowledge_bases": wanted})
    return await _state(*await _assistant(assistant_id, auth), auth)


@router.post("/assistant/{assistant_id}/move/back")
async def back(assistant_id: int, auth: AuthContext = Depends(get_auth_context)) -> dict[str, Any]:
    """It uses the old source again. The new Knowledge Base stays."""
    assistant, _ = await _assistant(assistant_id, auth)
    move = await run_in_threadpool(moves.find, "assistant", assistant_id)
    previous = move and move["previous"]
    if not previous:
        raise HTTPException(409, "This assistant has not been moved")
    if previous["rag_processor"] == "single_file_rag":
        try:
            await run_in_threadpool(uploaded_files.document_for_owner, previous["file_path"], assistant.owner)
        except ValueError as error:
            raise HTTPException(409, "Its old file no longer exists") from error
    else:
        entries = [entry for entry in previous["RAG_collections"].split(",") if entry.strip()]
        if not any(auth.can_access_kb(entry.strip()) != "none" for entry in entries):
            raise HTTPException(409, "Its old Knowledge Base no longer exists")
    if not await run_in_threadpool(moves.back, assistant_id, assistant, previous):
        raise HTTPException(409, "The assistant has just changed. Try again.")
    _audit(auth, "move_back", assistant_id, None)
    return await _state(*await _assistant(assistant_id, auth), auth)


def _audit(auth: AuthContext, action: str, assistant_id: int, details: dict | None) -> None:
    _db.write_audit_log(organization_id=auth.organization["id"], actor_user_id=auth.user["id"],
                        action=f"assistant.{action}", target_type="assistant", target_id=str(assistant_id),
                        details=details)
