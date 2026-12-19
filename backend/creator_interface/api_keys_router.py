"""Teachers' API keys: issuance, listing and revocation.

A teacher mints a key for an application of their own. Since the access design of
13 December 2026 a key names the assistants it opens: the ones the teacher picks, or, when
none are picked, the published assistants the teacher may use at that moment (the same rule
that converted the keys issued before). It opens them while the teacher may still use them.
The capability is gated per organization by the `api_access` feature flag.

The plaintext key is shown exactly once, at creation. Only its SHA-256 hash is stored;
listing returns metadata (prefix, label, status, timestamps, assistants), never the key.
"""

import time
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field

from lamb.auth_context import AuthContext, get_auth_context
from lamb import access_keys
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger

logger = get_logger(__name__)
security = HTTPBearer()
router = APIRouter()
db = LambDatabaseManager()

KEY_PREFIX = "lamb_ak_"


class CreateKeyBody(BaseModel):
    label: Optional[str] = Field(default=None, max_length=100)
    expires_in_days: Optional[int] = Field(default=None, ge=1, le=365)
    assistant_ids: Optional[List[int]] = Field(default=None, max_length=200)


class CreatedKey(BaseModel):
    id: int
    api_key: str          # full key, shown once
    key_prefix: str
    label: Optional[str]
    expires_at: Optional[int]
    assistant_ids: List[int]


class KeyInfo(BaseModel):
    id: int
    key_prefix: str
    label: Optional[str]
    status: str
    created_at: int
    last_used_at: Optional[int]
    expires_at: Optional[int]
    assistant_ids: List[int] = []


def _require_api_access(auth: AuthContext) -> None:
    if not (auth.organization or {}).get("id") or not auth.features.get("api_access"):
        raise HTTPException(
            status_code=403,
            detail="API access is not enabled for this organization.",
        )


def _usable(auth: AuthContext):
    """The published assistants this teacher may name in a key: owned or shared, of the organization."""
    return access_keys.teacher_published(db,
        auth.organization["id"], auth.user["id"], auth.user.get("email") or auth.user.get("user_email") or "")


@router.get("/assistants", dependencies=[Depends(security)])
async def key_assistants(auth: AuthContext = Depends(get_auth_context)):
    """The assistants a new key may open, for the page that makes keys (access design, decision 2)."""
    _require_api_access(auth)
    return [{"id": a["id"], "name": a.get("name") or f"#{a['id']}"} for a in _usable(auth)]


@router.post("", response_model=CreatedKey, status_code=201,
             dependencies=[Depends(security)])
async def create_key(body: CreateKeyBody,
                     auth: AuthContext = Depends(get_auth_context)):
    """Mint a new API key for the current creator user."""
    _require_api_access(auth)
    if auth.token_payload.get("takeover"):
        # A key would outlive the audited takeover session (#523).
        raise HTTPException(status_code=403,
                            detail="API keys cannot be created while an administrator is acting as this user.")

    usable = {a["id"] for a in _usable(auth)}
    named = set(body.assistant_ids) if body.assistant_ids else usable
    if not named:
        raise HTTPException(status_code=400, detail="You have no published assistant for a key to open.")
    if named - usable:
        raise HTTPException(status_code=400, detail=f"Assistants you cannot use: {sorted(named - usable)}")

    expires_at = None
    if body.expires_in_days and body.expires_in_days > 0:
        expires_at = int(time.time()) + body.expires_in_days * 86400

    try:
        created, raw = access_keys.issue(db, origin="teacher", organization_id=auth.organization["id"],
                                         owner_user_id=auth.user["id"], assistant_ids=named, label=body.label,
                                         expires_at=expires_at, created_by=auth.user["id"])
    except access_keys.KeyScopeChanged as exc:
        raise HTTPException(409, "The organization or selection changed. Review the assistants again.") from exc
    logger.info(f"API key {created['id']} created for user {auth.user.get('email')}, {len(named)} assistants")
    return CreatedKey(id=created["id"], api_key=raw, key_prefix=created["key_prefix"],
                      label=body.label, expires_at=expires_at, assistant_ids=created["assistant_ids"])


@router.get("", response_model=List[KeyInfo], dependencies=[Depends(security)])
async def list_keys(auth: AuthContext = Depends(get_auth_context)):
    """List the current user's API keys (metadata only)."""
    keys = access_keys.owned_by(db, auth.user["id"], origin="teacher")
    # Keep the management page reachable for an existing key holder even if
    # their current organization has stopped issuing keys.
    if not keys:
        _require_api_access(auth)
    return keys


@router.delete("/{key_id}", status_code=204, dependencies=[Depends(security)])
async def revoke_key(key_id: int, auth: AuthContext = Depends(get_auth_context)):
    """Revoke one of the current user's API keys."""
    if not access_keys.revoke(db, key_id, owner_user_id=auth.user["id"], by=auth.user["id"], origin="teacher"):
        raise HTTPException(status_code=404, detail="Key not found.")
    return None
