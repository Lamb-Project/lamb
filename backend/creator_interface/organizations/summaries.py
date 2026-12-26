"""Whether the fast model of an organization may write a summary of each Library document."""

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from lamb.library import summaries

from .common import current, security

router = APIRouter()


class SummarySetting(BaseModel):
    enabled: bool


def _view(organization: Dict[str, Any]) -> Dict[str, Any]:
    """The setting, and the provider and model that would receive the text."""
    allowed = summaries.service(str(organization["id"])) is not None
    return {"enabled": allowed, "service": summaries.fast_model(organization)}


@router.get("/org-admin/settings/document-summaries", tags=["Organization Admin - Settings"],
            summary="Summaries of the Library documents", dependencies=[Depends(security)])
async def get_summaries(request: Request, org: Optional[str] = None):
    school = current()
    admin = await school._settings_admin(request, org)
    return _view(school.db_manager.get_organization_by_id(admin["organization_id"]))


@router.put("/org-admin/settings/document-summaries", tags=["Organization Admin - Settings"],
            summary="Allow or stop the summaries of the Library documents", dependencies=[Depends(security)])
async def set_summaries(request: Request, setting: SummarySetting, org: Optional[str] = None):
    """From now on, the text of each imported document goes to the fast model of the organization. Off by default."""
    school = current()
    admin = await school._settings_admin(request, org)
    identity = admin["organization_id"]
    config = school.db_manager.get_organization_by_id(identity).get("config") or {}
    library = config.setdefault("setups", {}).setdefault("default", {}).setdefault("library", {})
    library[summaries.SETTING] = setting.enabled
    if not school.db_manager.update_organization_config(identity, config):
        raise HTTPException(status_code=500, detail="Failed to save the setting")
    return _view(school.db_manager.get_organization_by_id(identity))
