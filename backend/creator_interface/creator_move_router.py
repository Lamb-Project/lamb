"""System-admin correction for an individual Creator. See #424."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from lamb.auth_context import AuthContext, get_auth_context
from lamb.creator_migration import move_creator
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger

router = APIRouter(prefix="/users", tags=["User Management"])
logger = get_logger(__name__, component="API")
UserId = Annotated[int, Path(ge=1, lt=2**63)]


class Resources(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assistants: StrictBool = True
    prompt_templates: StrictBool = True
    kb_registry: StrictBool = True
    collections: StrictBool = True
    libraries: StrictBool = True
    lti_activities: StrictBool = True
    usage_logs: StrictBool = True


class MovePreview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    target_organization_slug: str = Field(min_length=1, max_length=255)
    conflict_strategy: Literal["rename", "fail", "skip"] = "rename"
    preserve_admin_role: StrictBool = False
    migrate_resources: Resources = Field(default_factory=Resources)


class MoveConfirmation(MovePreview):
    preview_id: str = Field(pattern=r"^[a-f0-9]{64}$")


def _run(auth, user_id, body):
    auth.require_system_admin()
    options = body.model_dump()
    preview_id = options.pop("preview_id", None)
    try:
        return move_creator(LambDatabaseManager(), auth.user["id"], user_id, options, preview_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Creator transfer could not finish (%s)", type(exc).__name__)
        raise HTTPException(500, "Could not complete the transfer. No changes were saved.") from exc


@router.post("/{user_id}/move/preview")
def preview_creator_move(user_id: UserId, body: MovePreview, auth: AuthContext = Depends(get_auth_context)):
    """Count linked records and show eligibility without changing the account."""
    return _run(auth, user_id, body)


@router.post("/{user_id}/move")
def apply_creator_move(user_id: UserId, body: MoveConfirmation, auth: AuthContext = Depends(get_auth_context)):
    """Confirm an unchanged preview and transfer the account and private work atomically."""
    return _run(auth, user_id, body)
