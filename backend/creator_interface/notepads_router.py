"""Private Creator documents and organization-wide, read-only sharing."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from lamb import notepads
from lamb.auth_context import allows_organization_shares, AuthContext, get_auth_context
from lamb.database_manager import LambDatabaseManager
from lamb.services.assistant_sharing_service import AssistantSharingService


def creator(response: Response, auth: AuthContext = Depends(get_auth_context)):
    if (auth.user.get("user_type") != "creator" or not auth.organization.get("id")
            or auth.organization["id"] != auth.user.get("organization_id")
            or auth.organization.get("status") == "suspended"):
        raise HTTPException(403, "Open a Creator workspace to use Notepads.")
    response.headers["Cache-Control"] = "private, no-store"
    return auth


router = APIRouter(tags=["Notepads"])
Caller = Annotated[AuthContext, Depends(creator)]
Identifier = Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")]
db = LambDatabaseManager()


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=notepads.MAX_CHARS)


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    pages: list[Page] = Field(max_length=1000)


class Edit(Document):
    revision: int = Field(strict=True, ge=1)


class Sharing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(strict=True, ge=1)
    is_shared: bool = Field(strict=True)


def scope(auth):
    return auth.organization["id"], auth.user["id"]


@router.get("")
def list_notepads(auth: Caller, search: str = Query("", max_length=120),
                  page: int = Query(1, ge=1, le=2_147_483_647), per_page: int = Query(20, ge=1, le=100)):
    return notepads.listing(db, *scope(auth), search, page, per_page,
                            include_shared=allows_organization_shares(auth))


@router.post("", status_code=201)
def create_notepad(body: Document, auth: Caller):
    result = notepads.create(db, *scope(auth), body)
    if getattr(auth, "team", None):
        auth.created_id = result["id"]
    return result


@router.get("/{notepad_id}")
def get_notepad(notepad_id: Identifier, auth: Caller):
    with notepads.session(db) as (c, p):
        return notepads.get(c, p, *scope(auth), notepad_id, include_shared=allows_organization_shares(auth))


@router.put("/{notepad_id}")
def edit_notepad(notepad_id: Identifier, body: Edit, auth: Caller):
    return notepads.change(db, *scope(auth), notepad_id, body.revision, doc=body)


@router.put("/{notepad_id}/sharing")
def share_notepad(notepad_id: Identifier, body: Sharing, auth: Caller):
    team = getattr(auth, "team", None)
    if team and team["role"] != "owner":
        raise HTTPException(403, "Only the Team owner may change sharing.")
    if body.is_shared:
        permission = AssistantSharingService().check_sharing_permission
        if not auth.features.get("sharing_enabled", True) or not permission(auth.user["id"]):
            raise HTTPException(403, "Sharing is disabled.")
        if team and (not auth.creator_user_id or not permission(auth.creator_user_id)):
            raise HTTPException(403, "Sharing is disabled for this Team owner.")
    return notepads.change(db, *scope(auth), notepad_id, body.revision, shared=body.is_shared)


@router.delete("/{notepad_id}", status_code=204)
def delete_notepad(notepad_id: Identifier, auth: Caller, revision: int = Query(..., ge=1)):
    notepads.change(db, *scope(auth), notepad_id, revision, delete=True)
