"""Organization administrators set publishing limits without changing live assistants."""
from contextlib import closing, contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from lamb import publication_quotas as limits
from lamb.auth_context import AuthContext, get_auth_context
from lamb.database_manager import LambDatabaseManager

router = APIRouter(tags=["Publication quotas"])
Caller = Annotated[AuthContext, Depends(get_auth_context)]


class Limit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_published_assistants: Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)] | None


@contextmanager
def _admin(auth, *, update=False):
    auth.require_org_admin()
    db = LambDatabaseManager()
    with closing(db.get_connection()) as c, c:
        c.execute("BEGIN IMMEDIATE" if update else "BEGIN")
        yield c, db.table_prefix


def _organization(c, p, slug, auth):
    row = c.execute(f"SELECT id FROM {p}organizations WHERE slug=?", (slug,)).fetchone()
    if not row or (not auth.is_system_admin and auth.organization.get("id") != row[0]):
        raise HTTPException(404, "Organization unavailable")
    return row[0]


def _creator(c, p, user_id, auth):
    user = limits.for_user(c, p, user_id)
    if (not user or not user["organization_id"] or user["user_type"] != "creator"
            or (not auth.is_system_admin and auth.organization.get("id") != user["organization_id"])):
        raise HTTPException(404, "Creator unavailable")
    return user


@router.get("/users/{user_id}/quota")
def user_quota(user_id: int, auth: Caller):
    with _admin(auth) as (c, p):
        return _creator(c, p, user_id, auth)


@router.put("/users/{user_id}/quota")
def set_user_quota(user_id: int, body: Limit, auth: Caller):
    """Use null to return to the organization or system default."""
    with _admin(auth, update=True) as (c, p):
        user = _creator(c, p, user_id, auth)
        limits.set_limit(c, p, user["organization_id"], user_id, body.max_published_assistants)
        return limits.for_user(c, p, user_id)


@router.get("/organizations/{slug}/quotas")
def organization_quotas(slug: str, auth: Caller, offset: int = Query(0, ge=0),
                        limit: int = Query(50, ge=1, le=100), search: str = Query("", max_length=160)):
    with _admin(auth) as (c, p):
        org_id = _organization(c, p, slug, auth)
        return limits.organization(c, p, org_id, offset, limit, search)


@router.put("/organizations/{slug}/quotas")
def set_organization_quota(slug: str, body: Limit, auth: Caller):
    """Use null to inherit the system default without touching personal overrides."""
    with _admin(auth, update=True) as (c, p):
        org_id = _organization(c, p, slug, auth)
        limits.set_limit(c, p, org_id, None, body.max_published_assistants)
        return limits.organization(c, p, org_id)
