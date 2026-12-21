"""Assistant usage, access and authoring defaults."""

import sqlite3
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from lamb.services.assistant_usage import assistant_usage
from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Optional
from lamb.auth_context import AuthContext, get_auth_context
from creator_interface.assistant_defaults import read_defaults, require_defaults_admin
from .common import current, logger, security
from .schemas import AssistantAccessUpdate, AssistantListItem, AssistantAccessInfo, AssistantUsageList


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


@router.get(
    "/org-admin/assistants/{assistant_id}/access",
    tags=["Organization Admin - Assistant Management"],
    summary="Get Assistant Access Info",
    description="""Get information about who has access to an assistant and all organization users.
\x20\x20\x20\x20
Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/assistants/123/access' \\
-H 'Authorization: Bearer <org_admin_token>'
```

Example Response:
```json
{
  "assistant": {
    "id": 123,
    "name": "Math_Tutor",
    "owner": "prof@university.edu",
    "published": true,
    "group_id": "assistant_123"
  },
  "users_with_access": [
    "prof@university.edu",
    "student1@university.edu"
  ],
  "organization_users": [
    {
      "id": 1,
      "email": "prof@university.edu",
      "name": "Professor Smith",
      "user_type": "creator",
      "is_owner": true
    },
    {
      "id": 2,
      "email": "student1@university.edu",
      "name": "Student One",
      "user_type": "end_user",
      "is_owner": false
    }
  ]
}
```
    """,
    dependencies=[Depends(security)],
    response_model=AssistantAccessInfo
)
async def get_assistant_access(request: Request, assistant_id: int, org: Optional[str] = None):
    """Get access information for an assistant"""
    school = current()
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = school.db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']

        admin_info = await school.verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']

        # Get assistant and verify it belongs to this organization
        assistants = school.db_manager.get_assistants_by_organization(org_id)
        assistant = next((a for a in assistants if a['id'] == assistant_id), None)

        if not assistant:
            raise HTTPException(
                status_code=404,
                detail="Assistant not found in this organization"
            )

        from lamb.modules.chat.student import database
        with database() as (db, p):
            users_with_access = [row[0] for row in db.execute(f"""
                SELECT u.user_email FROM {p}Creator_users u
                WHERE u.organization_id=? AND (u.user_email=? OR EXISTS (
                    SELECT 1 FROM {p}assistant_chat_grants g WHERE g.account_id=u.id AND g.assistant_id=?))
                ORDER BY u.user_email""", (org_id, assistant["owner"], assistant_id))]

        # Get all organization users
        org_users = school.db_manager.get_organization_users(org_id)
        organization_users = []
        for user in org_users:
            organization_users.append({
                "id": user['id'],
                "email": user['email'],
                "name": user['name'],
                "user_type": user.get('user_type', 'creator'),
                "is_owner": user['email'] == assistant['owner']
            })

        return AssistantAccessInfo(
            assistant=AssistantListItem(
                id=assistant['id'],
                name=assistant['name'],
                description=assistant.get('description'),
                owner=assistant['owner'],
                published=assistant.get('published', False),
                group_id=assistant.get('group_id'),
                created_at=assistant.get('created_at', 0)
            ),
            users_with_access=users_with_access,
            organization_users=organization_users
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting assistant access info: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/org-admin/assistants/{assistant_id}/access",
    tags=["Organization Admin - Assistant Management"],
    summary="Update Assistant Access",
    description="""Grant or revoke access to an assistant for multiple users.
    The owner cannot be removed from access.
\x20\x20\x20\x20
Example Request (Grant Access):
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/assistants/123/access' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "user_emails": ["student1@university.edu", "student2@university.edu"],
  "action": "grant"
}'
```

Example Request (Revoke Access):
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/assistants/123/access' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "user_emails": ["student1@university.edu"],
  "action": "revoke"
}'
```

Example Success Response:
```json
{
  "message": "Access updated successfully",
  "results": {
    "added": ["student1@university.edu", "student2@university.edu"],
    "removed": [],
    "already_member": [],
    "not_found": [],
    "errors": []
  }
}
```
    """,
    dependencies=[Depends(security)]
)
async def update_assistant_access(
    request: Request,
    assistant_id: int,
    access_update: AssistantAccessUpdate,
    org: Optional[str] = None
):
    """Grant or revoke access to an assistant for users"""
    school = current()
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = school.db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']

        admin_info = await school.verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']

        # Validate action
        if access_update.action not in ['grant', 'revoke']:
            raise HTTPException(
                status_code=400,
                detail="Action must be 'grant' or 'revoke'"
            )

        # Get assistant and verify it belongs to this organization
        assistants = school.db_manager.get_assistants_by_organization(org_id)
        assistant = next((a for a in assistants if a['id'] == assistant_id), None)

        if not assistant:
            raise HTTPException(
                status_code=404,
                detail="Assistant not found in this organization"
            )

        from lamb.modules.chat.student import database
        with database() as (db, p):
            db.execute("BEGIN IMMEDIATE")
            published = db.execute(f"""SELECT a.owner FROM {p}assistants a
                JOIN {p}assistant_publish pub ON pub.assistant_id=a.id
                WHERE a.organization_id=? AND a.id=?""", (org_id, assistant_id)).fetchone()
            if not published:
                raise HTTPException(400, "Publish the assistant before assigning access")
            results = {"added": [], "removed": [], "already_member": [], "not_found": [], "errors": []}
            for email in dict.fromkeys(access_update.user_emails):
                account = db.execute(f"SELECT id FROM {p}Creator_users WHERE user_email=? AND organization_id=?",
                                     (email, org_id)).fetchone()
                if not account:
                    raise HTTPException(400, "Account does not belong to this organization")
                if email == published["owner"] and access_update.action == "revoke":
                    raise HTTPException(403, "Cannot remove the assistant owner from access")
                if access_update.action == "grant":
                    change = db.execute(f"INSERT OR IGNORE INTO {p}assistant_chat_grants VALUES (?,?)",
                                        (assistant_id, account["id"]))
                    results["added" if change.rowcount else "already_member"].append(email)
                else:
                    change = db.execute(f"DELETE FROM {p}assistant_chat_grants WHERE assistant_id=? AND account_id=?",
                                        (assistant_id, account["id"]))
                    results["removed" if change.rowcount else "not_found"].append(email)
        return {"message": "Access updated successfully", "results": results}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating assistant access: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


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
