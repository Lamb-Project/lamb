"""Paged and legacy Creator account lists."""

from lamb.moodle.connection import public_user_config
from fastapi import APIRouter, Query, Depends
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.responses import JSONResponse
from typing import Optional, Literal
from lamb.auth_context import AuthContext, get_auth_context
from .schemas import ListUsersResponse, AdminUserPage
from .common import security


router = APIRouter()


@router.get("/admin/users/list", response_model=AdminUserPage, tags=["User Management"])
def paged_admin_users(
    auth: AuthContext = Depends(get_auth_context),
    limit: int = Query(10, ge=1, le=100),
    offset: int = Query(0, ge=0, lt=2**63),
    search: Optional[str] = Query(None, max_length=256),
    role: Optional[Literal["admin", "user"]] = None,
    user_type: Optional[Literal["creator", "end_user"]] = None,
    enabled: Optional[bool] = None,
    organization_id: Optional[int] = Query(None, ge=1, lt=2**63),
    auth_provider: Optional[Literal["non_lti", "lti_creator"]] = None,
    sort_by: Literal["name", "email", "created_at", "organization", "id"] = "id",
    sort_order: Literal["asc", "desc"] = "asc",
):
    """Page the system user directory. Filters are combined before paging."""
    from lamb.database_manager import LambDatabaseManager
    from lamb.list_query import page_data
    auth.require_system_admin()
    filters = {"search": search, "role": role, "user_type": user_type, "enabled": enabled,
               "organization_id": organization_id, "auth_provider": auth_provider}
    users, total, overall = LambDatabaseManager().get_creator_users_filtered(
        limit=limit, offset=offset, sort_by=sort_by, sort_order=sort_order, **filters
    )
    for user in users:
        user["user_config"] = public_user_config(user["user_config"])
    return {**page_data(users, total, limit, offset, filters, sort_by, sort_order),
            "unfiltered_total": overall}


@router.get(
    "/users",
    tags=["Admin - User Management"],
    summary="List All Creator Users (Admin Only)",
    description="""Retrieves a list of all creator users. Requires admin privileges.

Example Request (Admin):
```bash
curl -X GET 'http://localhost:8000/creator/users' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "success": true,
  "data": [
    {
      "id": 1,
      "email": "admin@example.com",
      "name": "Admin User",\x20\x20
      "role": "admin",
      "user_config": {},
      "organization": {
        "name": "LAMB System Organization",
        "slug": "lamb",\x20\x20
        "is_system": true
      },
      "organization_role": "admin"
    },
    {
      "id": 2,
      "email": "creator@example.com",
      "name": "Creator User",
      "role": "user",
      "user_config": {},
      "organization": {
        "name": "Engineering Department",
        "slug": "engineering",
        "is_system": false
      },
      "organization_role": "member"
    }
  ]
}
```

Example Forbidden Response:
```json
{
  "success": false,
  "error": "Access denied. Admin privileges required."
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"model": ListUsersResponse, "description": "Successfully retrieved users."},
    },
)
async def list_users(credentials: HTTPAuthorizationCredentials = Depends(security), auth: AuthContext = Depends(get_auth_context)):
    """List all creator users (admin only) as JSON"""
    # Check admin privileges via AuthContext
    if not auth.is_system_admin:
        return JSONResponse(
            status_code=403,
            content={
                "success": False,
                "error": "Access denied. Admin privileges required."
            }
        )

    # User is admin, proceed with fetching the list of users
    try:
        # Use the database_manager directly to get users with organization info
        from lamb.database_manager import LambDatabaseManager
        db_manager = LambDatabaseManager()

        users = db_manager.get_creator_users()

        if users is None:
            return JSONResponse(
                status_code=500,
                content={
                    "success": False,
                    "error": "Failed to retrieve users"
                }
            )

        users_with_roles = []

        for user in users:
            user_data = {
                "id": user.get("id"),
                "email": user.get("email"),
                "name": user.get("name"),
                "role": user.get("role", "user"),
                "enabled": user.get("enabled", True),
                "user_type": user.get("user_type", "creator"),
                "user_config": public_user_config(user.get("user_config", {})),
                "organization": user.get("organization"),
                "organization_role": user.get("organization_role"),
                "auth_provider": user.get("auth_provider", "password"),
                "lti_user_id": user.get("lti_user_id")
            }
            users_with_roles.append(user_data)

        return {
            "success": True,
            "data": users_with_roles
        }

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": f"Error retrieving users: {str(e)}"
            }
        )
