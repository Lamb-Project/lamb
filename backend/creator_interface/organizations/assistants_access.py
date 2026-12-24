"""Assistant usage, access and authoring defaults."""

import sqlite3
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from lamb.services.assistant_usage import assistant_usage
from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Optional
from lamb.auth_context import AuthContext, get_auth_context
from creator_interface.assistant_defaults import read_defaults, require_defaults_admin
from .common import current, logger
from .schemas import AssistantUsageList


router = APIRouter()


@router.get(
    "/org-admin/assistants",
    tags=["Organization Admin - Assistant Management"],
    summary="List assistant metadata and aggregate usage",
    response_model=AssistantUsageList,
    description="""One row per personal assistant with saved Creator chats and chats in active
    activities. Includes archived conversations. Message counts cover all saved history
    entries and are null for unreadable histories. Participants are distinct Creator or
    activity accounts, not verified people across courses. Last activity is the most
    recent chat update in epoch seconds. A system administrator can select one
    organization by slug or request all_organizations=true.""",
)
async def list_organization_assistants(
    response: Response, org: Optional[str] = None, all_organizations: bool = False,
    auth: AuthContext = Depends(get_auth_context),
):
    school = current()
    if not auth.is_system_admin and not auth.is_org_admin:
        raise HTTPException(403, "Organization admin privileges required")
    if all_organizations and not auth.is_system_admin:
        raise HTTPException(403, "System administrator privileges required")
    if all_organizations and org is not None:
        raise HTTPException(422, "Select one organization or all organizations")
    if all_organizations:
        target_id = None
    elif org:
        target = await run_in_threadpool(school.db_manager.get_organization_by_slug, org)
        if not target:
            raise HTTPException(404, "Organization not found")
        target_id = target["id"]
    else:
        target_id = 1 if auth.is_system_admin else auth.organization.get("id")
    if not auth.is_system_admin and (not target_id or target_id != auth.organization.get("id")):
        raise HTTPException(403, "Access denied for this organization")
    response.headers["Cache-Control"] = "private, no-store"
    try:
        assistants = await run_in_threadpool(
            assistant_usage, school.db_manager, target_id, all_organizations=all_organizations,
        )
    except sqlite3.Error:
        logger.error("Could not read the assistant usage summary")
        raise HTTPException(503, "Assistant usage is unavailable") from None
    return {"assistants": assistants}


@router.get("/organizations/{slug}/assistant-defaults")
async def get_organization_assistant_defaults(
    slug: str,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Get assistant defaults for a specific organization

    This endpoint retrieves the assistant_defaults configuration for the specified organization.
    Only accessible by organization admins or system admins.

    Args:
        slug: Organization slug identifier

    Returns:
        Dict containing the assistant_defaults object

    Raises:
        HTTPException: 403 outside the authorized organization, 404 if it does not exist.
    """
    school = current()
    require_defaults_admin(auth, slug)
    try:

        # Use OrganizationService instead of HTTP call
        org_service = school.OrganizationService()
        defaults = org_service.get_assistant_defaults(slug)

        if defaults is None:
            raise HTTPException(status_code=404, detail="Organization not found")

        return defaults

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching assistant defaults for {slug}: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/organizations/{slug}/assistant-defaults")
async def update_organization_assistant_defaults(
    slug: str,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Update assistant defaults for a specific organization

    This endpoint updates the assistant_defaults configuration for the specified organization.
    Only accessible by organization admins or system admins.

    Args:
        slug: Organization slug identifier
        request: Request containing the assistant_defaults JSON in body

    Returns:
        Dict with success message

    Raises:
        HTTPException: 403 outside the authorized organization, 404 if it does not exist.
    """
    school = current()
    require_defaults_admin(auth, slug)
    try:

        body = await read_defaults(request)

        # Use OrganizationService instead of HTTP call
        org_service = school.OrganizationService()
        updated_defaults = org_service.update_assistant_defaults(slug, body)

        if updated_defaults is None:
            raise HTTPException(status_code=404, detail="Organization not found")

        return {"success": True, "assistant_defaults": updated_defaults}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating assistant defaults for {slug}: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
