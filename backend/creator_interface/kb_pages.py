"""Fetch one page of owned collections and reconcile only those IDs with LAMB."""
from contextlib import closing
from datetime import datetime, timezone
import json
import time

from fastapi import HTTPException
import httpx
from lamb.service_log import kb_request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from lamb.database_manager import LambDatabaseManager
from lamb.list_query import page_data


class _Collection(BaseModel):
    # This allowlist also excludes any extra configuration returned by a remote KB.
    id: int = Field(gt=0, strict=True)
    name: str = Field(min_length=1)
    owner: str
    description: str | None = None
    creation_date: datetime | None = None
    document_count: int = Field(ge=0, strict=True)


class _Page(BaseModel):
    total: int = Field(ge=0, strict=True)
    items: list[_Collection] = Field(max_length=100)


def _created_at(value, fallback):
    if not value:
        return fallback
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp())


def _reconcile(items, user_id, org_id):
    """Match the legacy discovery behavior without a network request per collection."""
    if not items:
        return []
    db = LambDatabaseManager()
    table = db.table_prefix + "kb_registry"
    ids = [str(item.id) for item in items]
    placeholders = ",".join("?" for _ in ids)
    now = int(time.time())
    with closing(db.get_connection()) as c, c:
        def entries():
            rows = c.execute(f"""
                SELECT kb_id, owner_user_id, organization_id, is_shared, updated_at
                FROM {table} WHERE kb_id IN ({placeholders})
            """, ids)
            return {key: (owner, org, bool(shared), updated) for key, owner, org, shared, updated in rows}

        registry = entries()
        missing = [item for item in items if str(item.id) not in registry]
        if missing:
            # One transaction for discovery. A concurrent registration must never
            # change an existing owner, organization or sharing decision.
            c.executemany(f"""
                INSERT INTO {table}
                (kb_id, kb_name, owner_user_id, organization_id, is_shared, metadata, created_at, updated_at)
                VALUES (?,?,?,?,0,?,?,?) ON CONFLICT(kb_id) DO NOTHING
            """, [(str(item.id), item.name, user_id, org_id,
                   json.dumps({"original_creation_date": _created_at(item.creation_date, now)}),
                   _created_at(item.creation_date, now), now) for item in missing])
            registry = entries()
        result = []
        for item, key in zip(items, ids):
            owner, org, shared, updated = registry[key]
            if owner != user_id or org != org_id:
                raise HTTPException(status_code=502, detail="Knowledge base ownership could not be verified")
            result.append({"id": key, "name": item.name, "description": item.description or "",
                           "document_count": item.document_count, "is_shared": shared, "is_owner": True,
                           "can_modify": True, "shared_by": None, "created_at": _created_at(item.creation_date, None),
                           "updated_at": updated})
    return result


async def owned_page(manager, user, limit, offset, search, sort_by, sort_order):
    user_id, org_id = user.get("id"), user.get("organization_id")
    if not user_id or not org_id:
        raise HTTPException(status_code=403, detail="A Creator organization is required")
    try:
        config = manager._get_kb_config_for_user(user)
    except ValueError:
        raise HTTPException(status_code=503, detail="Knowledge Base connection is not configured") from None
    params = {"owner": str(user_id), "limit": limit, "offset": offset, "sort_by": sort_by, "sort_order": sort_order}
    if search:
        params["search"] = search
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await kb_request(user, client.get, config["url"].rstrip("/") + "/collections/page",
                                        headers=manager._get_auth_headers(config["token"]), params=params)
            if response.status_code in (404, 405, 422):
                raise HTTPException(status_code=503, detail="This knowledge base server does not support list pages")
            response.raise_for_status()
            page = _Page.model_validate(response.json())
            expected = min(limit, max(0, page.total - offset))
            if (any(item.owner != str(user_id) for item in page.items)
                    or len(page.items) != expected or len({item.id for item in page.items}) != expected):
                raise ValueError("Inconsistent collection page")
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="Knowledge Base query timed out") from None
    except (httpx.HTTPError, ValueError):
        raise HTTPException(status_code=502, detail="Could not retrieve a valid knowledge base page") from None
    items = await run_in_threadpool(_reconcile, page.items, user_id, org_id)
    return page_data(items, page.total, limit, offset, {"search": search}, sort_by, sort_order)
