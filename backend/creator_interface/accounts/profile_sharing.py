"""Teacher profile, visible collaborators and assistant sharing."""

from lamb.teams import team_owner
from fastapi import APIRouter, Query, Request, HTTPException, Depends
from typing import List
from lamb.auth_context import AuthContext, get_auth_context
from lamb.services.assistant_share_store import SharingConflict
from .schemas import (
    CurrentUserResponse,
    UpdateSharesRequest,
    ShareUserResponse,
    OrganizationUserResponse,
    SharingPermissionResponse,
)
from .common import current, logger, security


router = APIRouter()
sharing = APIRouter()


@router.get(
    "/user/current",
    tags=["User Management"],
    summary="Get Current User Info",
    description="""Retrieves basic information (ID, email, name) for the currently authenticated user based on the provided token.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/user/current' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "id": 1,
  "email": "user@example.com",
  "name": "Test User"
}
```
    """,
    dependencies=[Depends(security)],
    response_model=CurrentUserResponse,
    responses={
    },
)
async def get_current_user(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Get current user information from authentication token"""
    try:
        creator_user = auth.user

        # Return user information
        return {
            "id": creator_user["id"],
            "email": creator_user["email"],
            "name": creator_user["name"]
        }

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error getting current user: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/user/profile",
    tags=["User Management"],
    summary="Get Current User Profile (Resource Overview)",
    description="""Get the authenticated user's comprehensive profile including all owned resources
(assistants, knowledge bases, rubrics, templates) and resources shared with them.

This is a convenience alias for `GET /creator/admin/users/{user_id}/profile` using the
current user's ID.

Example Request:
```bash
curl -X GET 'http://localhost:9099/creator/user/profile' \\
-H 'Authorization: Bearer <user_token>'
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "User profile retrieved successfully"},
        401: {"description": "Authentication required"},
        500: {"description": "Internal server error"}
    }
)
async def get_own_profile(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Get comprehensive profile for the currently authenticated user."""
    try:
        creator_user = auth.user

        db = current().LambDatabaseManager()
        profile = db.get_user_profile(creator_user["id"])
        if not profile:
            raise HTTPException(status_code=404, detail="Profile not found")

        return profile

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error getting own profile: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@sharing.get(
    "/lamb/assistant-sharing/shared-with-me",
    tags=["Assistant Sharing"],
    summary="Get Assistants Shared With Me",
    description="""Returns a list of assistants that have been shared with the authenticated user.
\x20\x20\x20\x20
Example Request:
```bash
curl -X GET 'http://localhost:9099/creator/lamb/assistant-sharing/shared-with-me' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "assistants": [
    {
      "id": 123,
      "name": "1_Math Helper",
      "description": "Assists with math problems",
      "owner": "teacher@example.com",
      "shared_at": "2025-12-23T10:00:00Z",
      "shared_by_name": "John Doe",
      "metadata": {...}
    }
  ]
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        401: {"description": "Invalid authentication"},
        500: {"description": "Internal server error"}
    }
)
async def get_shared_assistants(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """
    Get list of assistants shared with the current user.
    """
    try:
        creator_user = auth.user

        user_id = creator_user.get('id')
        user_email = creator_user.get('email')
        logger.info(
            f"User {user_email} (ID: {user_id}) requesting shared assistants")

        # Use the assistant sharing service
        from lamb.services.assistant_sharing_service import AssistantSharingService
        sharing_service = AssistantSharingService()

        # Get shared assistants
        shared_assistants = sharing_service.get_shared_assistants(user_id)

        logger.info(
            f"Found {len(shared_assistants)} assistants shared with user {user_email}")

        return {
            "assistants": shared_assistants
        }

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error getting shared assistants: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error: {str(e)}"
        )


@sharing.get(
    "/lamb/assistant-sharing/check-permission",
    tags=["Assistant Sharing"],
    summary="Check Sharing Permission",
    description="""Check if the current user has permission to share assistants.

Sharing requires BOTH:
1. Organization has sharing_enabled = true (org-level setting)
2. User has can_share = true in their config (user-level setting, defaults to true)

Example Request:
```bash
curl -X GET 'http://localhost:9099/creator/lamb/assistant-sharing/check-permission' \\
-H 'Authorization: Bearer <user_token>'
```

Example Response (can share):
```json
{
  "can_share": true,
  "message": "User has sharing permission"
}
```

Example Response (cannot share):
```json
{
  "can_share": false,
  "message": "Sharing is disabled for your organization"
}
```
    """,
    dependencies=[Depends(security)],
    response_model=SharingPermissionResponse,
    responses={
        401: {"description": "Invalid authentication"},
        500: {"description": "Internal server error"}
    }
)
async def check_sharing_permission_endpoint(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Check if sharing is enabled for current user's organization"""
    try:
        creator_user = auth.user

        user_id = creator_user.get('id')
        user_email = creator_user.get('email')
        logger.info(f"User {user_email} checking sharing permission")

        from lamb.services.assistant_sharing_service import AssistantSharingService
        sharing_service = AssistantSharingService()

        can_share = sharing_service.check_sharing_permission(user_id)
        if getattr(auth, "team", None):
            from ..team_access import require_share_permission
            try:
                require_share_permission(current().db_manager, auth)
            except HTTPException:
                can_share = False

        message = "User has sharing permission" if can_share else "Sharing is disabled for your organization or user"
        logger.info(f"User {user_email} sharing permission: {can_share}")

        return SharingPermissionResponse(can_share=can_share, message=message)

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error checking sharing permission: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error: {str(e)}"
        )


@sharing.get(
    "/lamb/assistant-sharing/organization-users",
    tags=["Assistant Sharing"],
    summary="Get Organization Users for Sharing",
    description="""Get list of users in the current user's organization for the sharing UI.
Returns users excluding the current user, sorted alphabetically by name.

Example Request:
```bash
curl -X GET 'http://localhost:9099/creator/lamb/assistant-sharing/organization-users' \\
-H 'Authorization: Bearer <user_token>'
```

Example Response:
```json
[
  {"email": "jane@example.com", "name": "Jane Smith", "user_type": "creator"},
  {"email": "bob@example.com", "name": "Bob Wilson", "user_type": "creator"}
]
```
    """,
    dependencies=[Depends(security)],
    response_model=List[OrganizationUserResponse],
    responses={
        401: {"description": "Invalid authentication"},
        403: {"description": "Sharing not enabled for organization"},
        500: {"description": "Internal server error"}
    }
)
async def get_organization_users_endpoint(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Get list of users in current user's organization for sharing UI"""
    try:
        creator_user = auth.user

        user_id = creator_user.get('id')
        user_email = creator_user.get('email')
        logger.info(f"User {user_email} requesting organization users for sharing")

        from lamb.services.assistant_sharing_service import AssistantSharingService
        sharing_service = AssistantSharingService()

        # Check if sharing is enabled
        if not sharing_service.check_sharing_permission(user_id):
            raise HTTPException(
                status_code=403,
                detail="Sharing is not enabled for your organization"
            )

        users = sharing_service.get_organization_users(user_id)
        logger.info(f"Found {len(users)} organization users for sharing UI")

        return users

    except HTTPException as he:
        raise he
    except ValueError as e:
        logger.error(f"Error getting organization users: {str(e)}")
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.exception("Could not read the sharing directory")
        raise HTTPException(status_code=500, detail="Unable to load recipients") from e


@sharing.get(
    "/lamb/assistant-sharing/shares/{assistant_id}",
    tags=["Assistant Sharing"],
    summary="Get Assistant Shares",
    description="""Get list of users an assistant is shared with.
Only the assistant owner or organization admin can view this information.

Example Request:
```bash
curl -X GET 'http://localhost:9099/creator/lamb/assistant-sharing/shares/123' \\
-H 'Authorization: Bearer <user_token>'
```

Example Response:
```json
[
  {
    "user_email": "jane@example.com",
    "user_name": "Jane Smith",
    "shared_at": 1730908800,
    "shared_by_name": "John Doe"
  }
]
```
    """,
    dependencies=[Depends(security)],
    response_model=List[ShareUserResponse],
    responses={
        401: {"description": "Invalid authentication"},
        403: {"description": "Only owner or org admin can view shares"},
        404: {"description": "Assistant not found"},
        500: {"description": "Internal server error"}
    }
)
async def get_assistant_shares_endpoint(request: Request, assistant_id: int, auth: AuthContext = Depends(get_auth_context)):
    """Get list of users an assistant is shared with"""
    try:
        creator_user = auth.user
        user_email = creator_user.get('email')
        logger.info(f"User {user_email} requesting shares for assistant {assistant_id}")

        # Get assistant to check ownership
        assistant = current().db_manager.get_assistant_by_id(assistant_id)
        if not assistant:
            raise HTTPException(status_code=404, detail="Assistant not found")

        # Check authorization: owner, system admin, or org admin
        is_owner = assistant.owner == user_email
        can_administer = not team_owner(assistant.owner) and (
            auth.is_system_admin or (auth.is_org_admin and auth.organization.get("id") == assistant.organization_id)
        )
        if not is_owner and not can_administer:
            logger.warning(f"User {user_email} denied access to shares for assistant {assistant_id}")
            raise HTTPException(
                status_code=403,
                detail="Only the assistant owner, system admin, or organization admin can view sharing settings"
            )

        from lamb.services.assistant_sharing_service import AssistantSharingService
        sharing_service = AssistantSharingService()

        shares = sharing_service.get_assistant_shares(assistant_id)
        logger.info(f"Found {len(shares)} shares for assistant {assistant_id}")

        return shares

    except HTTPException as he:
        raise he
    except ValueError as e:
        logger.error(f"Error getting assistant shares: {str(e)}")
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.exception("Could not read assistant shares")
        raise HTTPException(status_code=500, detail="Unable to load sharing details") from e


@sharing.put(
    "/lamb/assistant-sharing/shares/{assistant_id}",
    tags=["Assistant Sharing"],
    summary="Update Assistant Shares",
    description="""Update the list of users an assistant is shared with.
Send the complete recipient list in user_emails. Include expected_user_ids with
the IDs returned when opening the editor, including an empty list for the first
grant. A changed list returns 409. Reload and review it before saving again.
The owner or an authorized administrator can replace the list atomically.

Example Request:
```bash
curl -X PUT 'http://localhost:9099/creator/lamb/assistant-sharing/shares/123' \\
-H 'Authorization: Bearer <user_token>' \\
-H 'Content-Type: application/json' \\
-d '{"user_emails": ["jane@example.com", "bob@example.com"]}'
```

Example Response:
```json
[
  {
    "user_email": "jane@example.com",
    "user_name": "Jane Smith",
    "shared_at": 1730908800,
    "shared_by_name": "John Doe"
  },
  {
    "user_email": "bob@example.com",
    "user_name": "Bob Wilson",
    "shared_at": 1730908900,
    "shared_by_name": "John Doe"
  }
]
```
    """,
    dependencies=[Depends(security)],
    response_model=List[ShareUserResponse],
    responses={
        401: {"description": "Invalid authentication"},
        403: {"description": "Only owner or org admin can manage shares / Sharing not enabled"},
        409: {"description": "Sharing changed while the editor was open"},
        404: {"description": "Assistant not found"},
        500: {"description": "Internal server error"}
    }
)
async def update_assistant_shares_endpoint(
    request: Request,
    assistant_id: int,
    shares_request: UpdateSharesRequest,
    auth: AuthContext = Depends(get_auth_context)
):
    """Update the list of users an assistant is shared with"""
    try:
        creator_user = auth.user
        user_id = creator_user.get('id')
        user_email = creator_user.get('email')
        logger.info(f"User {user_email} updating shares for assistant {assistant_id}")

        # Get assistant to check ownership
        assistant = current().db_manager.get_assistant_by_id(assistant_id)
        if not assistant:
            raise HTTPException(status_code=404, detail="Assistant not found")

        # Check authorization: owner, system admin, or org admin
        is_owner = assistant.owner == user_email
        can_administer = not team_owner(assistant.owner) and (
            auth.is_system_admin or (auth.is_org_admin and auth.organization.get("id") == assistant.organization_id)
        )
        if not is_owner and not can_administer:
            logger.warning(f"User {user_email} denied update shares for assistant {assistant_id}")
            raise HTTPException(
                status_code=403,
                detail="Only the assistant owner, system admin, or organization admin can manage sharing"
            )

        from lamb.services.assistant_sharing_service import AssistantSharingService
        sharing_service = AssistantSharingService()

        # Check if sharing is enabled (when adding shares)
        if len(shares_request.user_emails) > 0 and not sharing_service.check_sharing_permission(user_id):
            raise HTTPException(
                status_code=403,
                detail="Sharing is not enabled for your organization"
            )

        # Update shares using emails
        updated_shares = sharing_service.update_assistant_shares_by_email(
            assistant_id=assistant_id,
            user_emails=shares_request.user_emails,
            expected_user_ids=shares_request.expected_user_ids,
            current_user_id=user_id
        )

        logger.info(f"Updated shares for assistant {assistant_id}: now shared with {len(updated_shares)} users")

        return updated_shares

    except SharingConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except HTTPException as he:
        raise he
    except ValueError as e:
        logger.error(f"Error updating assistant shares: {str(e)}")
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError as e:
        logger.error(f"Permission error updating assistant shares: {str(e)}")
        raise HTTPException(status_code=403, detail=str(e))
    except Exception as e:
        logger.exception("Could not save assistant shares")
        raise HTTPException(status_code=500, detail="Unable to save sharing changes") from e


@sharing.put(
    "/lamb/assistant-sharing/user-permission/{user_id}",
    tags=["Assistant Sharing"],
    summary="Update User Sharing Permission",
    description="""Admin endpoint to toggle a user's ability to share assistants.

Example Request:
```bash
curl -X PUT 'http://localhost:9099/creator/lamb/assistant-sharing/user-permission/123?can_share=false' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "message": "User sharing permission updated successfully",
  "user_id": 123,
  "can_share": false
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Permission updated successfully"},
        401: {"description": "Invalid authentication"},
        403: {"description": "Admin access required"},
        404: {"description": "User not found"},
        500: {"description": "Internal server error"}
    }
)
async def update_user_sharing_permission_endpoint(
    request: Request,
    user_id: int,
    can_share: bool = Query(..., description="Whether the user can share assistants"),
    auth: AuthContext = Depends(get_auth_context)
):
    """Admin endpoint to toggle a user's ability to share assistants."""
    try:
        creator_user = auth.user
        admin_user_id = creator_user.get('id')
        admin_email = creator_user.get('email')
        logger.info(f"Admin {admin_email} updating sharing permission for user {user_id} to can_share={can_share}")

        from lamb.services.assistant_sharing_service import AssistantSharingService
        sharing_service = AssistantSharingService()

        sharing_service.update_user_sharing_permission(
            user_id=user_id,
            can_share=can_share,
            admin_user_id=admin_user_id
        )

        logger.info(f"Admin {admin_email} successfully updated sharing permission for user {user_id}")

        return {
            "message": "User sharing permission updated successfully",
            "user_id": user_id,
            "can_share": can_share
        }

    except ValueError as e:
        logger.error(f"Error updating user sharing permission: {str(e)}")
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError as e:
        logger.error(f"Permission error updating user sharing permission: {str(e)}")
        raise HTTPException(status_code=403, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating user sharing permission: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error: {str(e)}"
        )
