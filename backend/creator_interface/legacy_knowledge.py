"""Knowledge Bases that are still on the old KB Server. LAMB 1.2 removes this file (#792).

They can be listed, read, asked, shared and deleted, so the assistants that use them
keep working. Nothing new is created or ingested here: that is ``lamb.knowledge``.

The registry in LAMB says whose they are. An installation without a KB Server has none.
"""
import asyncio
import datetime
from typing import Any, BinaryIO
from urllib.parse import quote

import httpx
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger
from lamb.service_log import kb_failure, kb_request, upstream_failure

from .kb_document_citations import document_attribution

logger = get_logger(__name__, component="KB")
FROZEN = ("This Knowledge Base is on the old KB Server, so it can only be read, asked, shared or deleted. "
          "Create a new one from documents of a Library to change its content.")
TIMEOUT = httpx.Timeout(60.0, connect=5.0)
PAGE = 1000


def connection(user: dict[str, Any]) -> dict[str, str] | None:
    """Address and token of the KB Server of the user's organization, or None when it has none."""
    from lamb.completions.org_config_resolver import OrganizationConfigResolver

    kb = OrganizationConfigResolver(user["email"]).get_knowledge_base_config()
    if not kb.get("server_url") or not kb.get("api_token"):
        return None
    return {"url": kb["server_url"].rstrip("/"), "token": kb["api_token"]}


async def _ask(user: dict[str, Any], method: str, path: str, **options) -> Any:
    """The answer of the KB Server. Its own words stay in the log of that server."""
    server = await run_in_threadpool(connection, user)
    if server is None:
        kb_failure(user, reason="configuration")
        raise HTTPException(503, "The old KB Server is not configured for your organization")
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await kb_request(user, client.request, method, server["url"] + path,
                                        headers={"Authorization": "Bearer " + server["token"]}, **options)
            if response.status_code == 404:
                raise HTTPException(404, "Not found on the old KB Server")
            if response.status_code in (400, 422):
                raise HTTPException(422, "The old KB Server did not accept the request")
            if not response.is_success:
                if not upstream_failure(response.status_code):
                    kb_failure(user, reason="unexpected")
                raise HTTPException(502, "The old KB Server could not answer")
            return response.json() if response.content else {}
    except httpx.TimeoutException:
        raise HTTPException(504, "The old KB Server took too long to answer") from None
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "The old KB Server does not answer") from None


def _number(kb_id: str) -> str:
    """Its collections have numbers. Nothing else may reach a path of that server."""
    if not (kb_id.isascii() and kb_id.isdecimal()):
        raise HTTPException(404, "Knowledge base not found")
    return str(int(kb_id))


def _seconds(value: Any) -> int | None:
    if not isinstance(value, str):
        return value if type(value) is int else None
    try:
        moment = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return int((moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)).timestamp())


async def _collection(user: dict[str, Any], kb_id: str, level: str) -> dict[str, Any]:
    found = await _ask(user, "GET", f"/collections/{_number(kb_id)}")
    if not isinstance(found, dict):
        raise HTTPException(502, "The old KB Server could not answer")
    if level == "owner" and str(found.get("owner")) != str(user["id"]):
        raise HTTPException(403, "The old KB Server has another owner for this Knowledge Base")
    return found


def _register(user: dict[str, Any], collections: list[dict[str, Any]]) -> None:
    """Before LAMB kept a registry, a Knowledge Base existed only on the KB Server."""
    db = LambDatabaseManager()
    for row in collections:
        kb_id = str(row["id"])
        if not row.get("name") or db.get_kb_registry_entry(kb_id):
            continue
        created = _seconds(row.get("creation_date"))
        if db.register_kb(kb_id, row["name"], user["id"], user["organization_id"],
                          metadata={"original_creation_date": created} if created else None) and created:
            db.update_kb_registry_created_at(kb_id, created)


async def owned(user: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], bool]:
    """What the server says of the user's own ones, by ID, and whether it answered.

    One that LAMB does not have in its registry yet is added to it.
    """
    if await run_in_threadpool(connection, user) is None:
        return {}, True
    collections: list[dict[str, Any]] = []
    asked = 0
    try:
        while asked is not None:
            page = await _ask(user, "GET", "/collections",
                              params={"owner": str(user["id"]), "skip": asked, "limit": PAGE})
            rows = page.get("items") if isinstance(page, dict) else None
            if not isinstance(rows, list):
                raise HTTPException(502, "The old KB Server could not answer")
            collections += [row for row in rows if isinstance(row, dict) and type(row.get("id")) is int
                            and str(row.get("owner")) == str(user["id"])]
            asked = asked + PAGE if len(rows) == PAGE else None
    except HTTPException as error:
        logger.warning("Listing Knowledge Bases without the old KB Server (%s)", error.status_code)
        return {}, False
    await run_in_threadpool(_register, user, collections)
    return {str(row["id"]): row for row in collections}, True


def summary(entry: dict[str, Any], owner: bool, found: dict[str, Any] | None = None) -> dict[str, Any]:
    found = found or {}
    return {"id": entry["kb_id"], "name": found.get("name") or entry["kb_name"], "legacy": True,
            "description": found.get("description") or (entry["metadata"] or {}).get("description", ""),
            "document_count": found.get("document_count"), "is_owner": owner, "can_modify": False,
            "is_shared": entry["is_shared"],
            "shared_by": None if owner else entry["owner_name"] or entry["owner_email"],
            "created_at": entry["created_at"], "updated_at": entry["updated_at"]}


def _file(row: dict[str, Any], address: str, sources: bool) -> dict[str, Any]:
    # Plugin parameters can hold credentials. Only the citation leaves.
    params = row.get("plugin_params")
    citation = params.get("citation") if isinstance(params, dict) else None
    url = row.get("file_url") or ""
    return {"id": str(row.get("id")), "filename": row.get("original_filename") or row.get("filename") or "",
            "citation": citation if isinstance(citation, str) else "", "status": row.get("status"),
            "document_count": row.get("document_count", 0), "size": row.get("file_size", row.get("size", 0)),
            "content_type": row.get("content_type") or "application/octet-stream",
            "created_at": _seconds(row.get("created_at")),
            "file_url": address + url if url.startswith("/") else url,
            **(document_attribution(row) if sources else {})}


async def details(entry: dict[str, Any], user: dict[str, Any], level: str, *,
                  sources: bool = False) -> dict[str, Any]:
    """Its description and its files. Check access before calling this."""
    number = _number(entry["kb_id"])
    found, files = await asyncio.gather(
        _collection(user, number, level), _ask(user, "GET", f"/collections/{number}/files"))
    if not isinstance(files, list):
        raise HTTPException(502, "The old KB Server could not answer")
    server = await run_in_threadpool(connection, user)
    return {**summary(entry, level == "owner", {**found, "document_count": len(files)}),
            "files": [_file(row, server["url"], sources) for row in files if isinstance(row, dict)]}


async def query(kb_id: str, user: dict[str, Any], level: str, text: str, top_k: int,
                threshold: float) -> dict[str, Any]:
    await _collection(user, kb_id, level)
    found = await _ask(user, "POST", f"/collections/{_number(kb_id)}/query", params={"plugin_name": "simple_query"},
                       json={"query_text": text, "plugin_params": {"top_k": top_k, "threshold": threshold}})
    results = found.get("results") if isinstance(found, dict) else None
    if not isinstance(results, list):
        raise HTTPException(502, "The old KB Server could not answer")
    return {"status": "success", "kb_id": kb_id, "query": text, "results": results}


async def delete(kb_id: str, user: dict[str, Any]) -> None:
    """Delete its passages and files. One that is already gone there counts as deleted."""
    try:
        await _collection(user, kb_id, "owner")
        await _ask(user, "DELETE", f"/collections/{_number(kb_id)}")
    except HTTPException as error:
        if error.status_code != 404:
            raise


async def delete_file(kb_id: str, file_id: str, user: dict[str, Any]) -> None:
    await _collection(user, kb_id, "owner")
    await _ask(user, "DELETE", f"/collections/{_number(kb_id)}/files/{_number(file_id)}")


async def files(kb_id: str, user: dict[str, Any]) -> list[dict[str, Any]]:
    """Its files as the server keeps them, to copy them. Never send these rows to a browser."""
    await _collection(user, kb_id, "owner")
    found = await _ask(user, "GET", f"/collections/{_number(kb_id)}/files")
    if not isinstance(found, list):
        raise HTTPException(502, "The old KB Server could not answer")
    return [row for row in found if isinstance(row, dict) and type(row.get("id")) is int]


async def original(row: dict[str, Any], user: dict[str, Any], target: BinaryIO, limit: int) -> bool:
    """Write the uploaded file to ``target``. False when the server does not have it."""
    # The path below its public folder. The address in ``file_url`` can be of another host.
    _, public, name = str(row.get("file_path") or "").replace("\\", "/").partition("/static/")
    if not public or ".." in name.split("/"):
        return False
    server = await run_in_threadpool(connection, user)
    if server is None:
        raise HTTPException(503, "The old KB Server is not configured for your organization")
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client, client.stream(
                "GET", f"{server['url']}/static/{quote(name)}",
                headers={"Authorization": "Bearer " + server["token"]}) as response:
            if response.status_code == 404:
                return False
            if not response.is_success:
                raise HTTPException(502, "The old KB Server could not answer")
            async for part in response.aiter_bytes():
                if target.tell() + len(part) > limit:
                    raise HTTPException(413, "The file is too large for a Library")
                await run_in_threadpool(target.write, part)
    except httpx.TimeoutException:
        raise HTTPException(504, "The old KB Server took too long to answer") from None
    except httpx.HTTPError:
        raise HTTPException(503, "The old KB Server does not answer") from None
    return True


async def saved_text(row: dict[str, Any], user: dict[str, Any]) -> str:
    """The text of its passages, for a web page, a video or a lost original."""
    try:
        found = await _ask(user, "GET", f"/files/{row['id']}/content")
    except HTTPException as error:
        if error.status_code == 404:
            return ""
        raise
    text = found.get("content") if isinstance(found, dict) else None
    return await run_in_threadpool(without_overlap, text) if isinstance(text, str) else ""


def without_overlap(text: str) -> str:
    """The server joins passages with a line break, and each one can repeat the end of the one before."""
    kept, start = [], 0
    end = text.find("\n")
    while end != -1:
        # Fewer letters than these can be a real repetition.
        opening = text[end + 1:end + 21]
        place = text.find(opening, max(start, end - 4000), end) if len(opening) == 20 else -1
        while place != -1 and not text.startswith(text[place:end], end + 1):
            place = text.find(opening, place + 1, end)
        if place != -1:
            kept.append(text[start:end])
            start = 2 * end + 1 - place
        end = text.find("\n", max(end + 1, start))
    return "".join(kept) + text[start:]
