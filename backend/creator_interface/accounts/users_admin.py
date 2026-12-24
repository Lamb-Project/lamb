"""List, provision and manage Creator accounts."""

from contextlib import closing
from typing import Literal
from fastapi import APIRouter, Request, Form, HTTPException, Depends
from starlette.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
import time
from creator_interface.request_data import positive_id, read_object
from lamb.auth_context import AuthContext, get_auth_context
from .schemas import (
    CreateUserAdminResponse,
    UpdatePasswordAdminResponse,
    EmailRoleUpdateResponse,
    RoleUpdateResponse,
    EmailRoleUpdate,
)
from .common import current, logger, security


router = APIRouter()
accounts = APIRouter()


@router.post(
    "/admin/users/create",
    tags=["Admin - User Management"],
    summary="Create New User (Admin Only)",
    description="""Allows an admin user to create a new creator user with a specified role (default 'user').

Example Request (Admin):
```bash
curl -X POST 'http://localhost:8000/creator/admin/users/create' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/x-www-form-urlencoded' \\
--data-urlencode 'email=anotheruser@example.com' \\
--data-urlencode 'name=Another User' \\
--data-urlencode 'password=securepass' \\
--data-urlencode 'role=user'
```

Example Success Response:
```json
{
  "success": true,
  "message": "User anotheruser@example.com created successfully"
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"model": CreateUserAdminResponse, "description": "User created successfully."},
    },
)
async def create_user_admin(
    request: Request,
    email: str = Form(...),
    name: str = Form(...),
    password: str = Form(...),
    role: str = Form("user"),
    organization_id: int = Form(None),
    user_type: Literal["creator"] = Form("creator"),
    auth: AuthContext = Depends(get_auth_context)
):
    """Create a new user (admin only)"""
    if not auth.is_system_admin:
        return JSONResponse(
            status_code=403,
            content={
                "success": False,
                "error": "Access denied. Admin privileges required."
            }
        )

    # User is admin, proceed with creating a new user
    try:
        user_creator = current().UserCreatorManager()
        # Pass the role, organization_id, and user_type parameters to create_user method
        result = await user_creator.create_user(email, name, password, role, organization_id, user_type)

        if result["success"]:
            return JSONResponse(
                status_code=200,
                content={
                    "success": True,
                    "message": f"User {email} created successfully"
                }
            )
        else:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": result["error"]
                }
            )

    except Exception:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": "Server error"
            }
        )


@router.post(
    "/admin/users/update-password",
    tags=["Admin - User Management"],
    summary="Update User Password (Admin Only)",
    description="""Allows an admin user to update the password for any creator user, identified by email.

Example Request (Admin):
```bash
curl -X POST 'http://localhost:8000/creator/admin/users/update-password' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/x-www-form-urlencoded' \\
--data-urlencode 'email=user@example.com' \\
--data-urlencode 'new_password=newStrongPassword123'
```

Example Success Response:
```json
{
  "success": true,
  "message": "Password for user user@example.com updated successfully"
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"model": UpdatePasswordAdminResponse, "description": "Password updated successfully."},
    },
)
async def update_user_password_admin(
    request: Request,
    email: str = Form(...),
    new_password: str = Form(...),
    auth: AuthContext = Depends(get_auth_context)
):
    """Update a user's password (admin only)"""
    if not auth.is_system_admin:
        return JSONResponse(
            status_code=403,
            content={
                "success": False,
                "error": "Access denied. Admin privileges required."
            }
        )

    # User is admin, proceed with updating the password
    try:
        user_creator = current().UserCreatorManager()
        result = await user_creator.update_user_password(email, new_password)

        if result["success"]:
            return JSONResponse(
                status_code=200,
                content={
                    "success": True,
                    "message": f"Password for user {email} updated successfully"
                }
            )
        else:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": result["error"]
                }
            )

    except Exception:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": "Server error"
            }
        )


@accounts.put(
    "/admin/users/update-role-by-email",
    tags=["Admin - User Management"],
    summary="Update User Role by Email (Admin Only)",
    description="""Allows an admin user to update the role ('admin' or 'user') of any user, identified by their email address.

Example Request (Promote to Admin):
```bash
curl -X PUT 'http://localhost:8000/creator/admin/users/update-role-by-email' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{"email": "user@example.com", "role": "admin"}'
```

Example Success Response:
```json
{
  "success": true,
  "message": "User role updated to admin",
  "data": {
    "email": "user@example.com",
    "role": "admin"
  }
}
```
    """,
    dependencies=[Depends(security)],
    response_model=EmailRoleUpdateResponse,
    responses={
    },
)
async def update_user_role_by_email(
    role_update: EmailRoleUpdate,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """Update a user's role (admin or user) directly using their email address.
    The update is stored on the Creator account."""
    try:
        if not auth.is_system_admin:
            raise HTTPException(
                status_code=403,
                detail="Administrator privileges required"
            )

        # Validation check for role
        new_role = role_update.role
        if new_role not in ["admin", "user"]:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid role: {new_role}. Must be 'admin' or 'user'"
            )

        if new_role == 'admin':
            _check_global_promotion(current().db_manager.get_creator_user_by_email(role_update.email))
        lamb_result = current().db_manager.update_creator_user_role(role_update.email, new_role)

        if not lamb_result:
            raise HTTPException(
                status_code=400,
                detail=f"Failed to update user role in database. User may not exist."
            )


        return {
            "success": True,
            "message": f"User role updated to {new_role}",
            "data": {"email": role_update.email, "role": new_role}
        }

    except HTTPException:
        # Re-raise HTTP exceptions
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error: {str(e)}"
        )


@accounts.put(
    "/admin/users/{user_id}/update-role",
    tags=["Admin - User Management"],
    summary="Update User Role by ID (Admin Only)",
    description="""Allows an admin user to update the role ('admin' or 'user') of any user, identified by their LAMB creator user ID. **Note:** The primary admin (ID 1) role cannot be changed.

Example Request (Update user ID 2 to Admin):
```bash
curl -X PUT 'http://localhost:8000/creator/admin/users/2/update-role' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{"role": "admin"}'
```

Example Success Response:
```json
{
  "success": true,
  "message": "User role updated to admin",
  "data": {
    "user_id": "2",
    "role": "admin"
  }
}
```
    """,
    dependencies=[Depends(security)],
    response_model=RoleUpdateResponse,
    responses={
    },
)
async def update_user_role_admin(
    user_id: str,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """Update an existing Creator account, keeping the primary administrator unchanged."""
    if not auth.is_system_admin:
        raise HTTPException(403, "Administrator privileges required")

    data = await read_object(request)
    role = data.get("role")
    if not role:
        raise HTTPException(400, "Role is required in request body")
    if role not in ("admin", "user"):
        raise HTTPException(400, "Role must be either 'admin' or 'user'")

    target = positive_id(user_id, "user_id")
    if target == 1:
        raise HTTPException(403, "Cannot change role for primary admin user (ID 1)")

    try:
        updated = await run_in_threadpool(_save_creator_role, target, role)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Could not save Creator role for account %s", target)
        raise HTTPException(500, "Could not update the user role") from None
    if not updated:
        raise HTTPException(404, f"Creator user not found with ID: {user_id}")

    return {
        "success": True,
        "message": f"User role updated to {role}",
        "data": {"user_id": user_id, "role": role}
    }


def _check_global_promotion(user):
    if user and user.get('auth_provider') == 'lti_creator':
        raise HTTPException(400, 'An LTI-Creator can administer an organization but cannot be a global administrator.')


def _save_creator_role(user_id: int, role: str) -> bool:
    # Keep the write on the selected account if the directory changed since it was opened.
    creator = current()
    connection = creator.db_manager.get_connection()
    if connection is None:
        raise RuntimeError("Database unavailable")
    with closing(connection), connection:
        connection.execute("BEGIN IMMEDIATE")
        if role == 'admin':
            row = connection.execute(
                f"SELECT auth_provider FROM {creator.db_manager.table_prefix}Creator_users WHERE id=?", (user_id,)
            ).fetchone()
            if row:
                _check_global_promotion({"auth_provider": row[0]})
        result = connection.execute(
            f"UPDATE {creator.db_manager.table_prefix}Creator_users SET role = ?, updated_at = ? WHERE id = ?",
            (role, int(time.time()), user_id),
        )
        return result.rowcount == 1


@accounts.put(
    "/admin/users/{user_id}/status",
    tags=["Admin - User Management"],
    summary="Enable/Disable User (Admin Only)",
    description="""Allows an admin user to enable or disable any user by their LAMB creator user ID.
    Disabled users will not be able to log in to the system.

Example Request (Disable user ID 2):
```bash
curl -X PUT 'http://localhost:8000/creator/admin/users/2/status' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{"enabled": false}'
```

Example Success Response:
```json
{
  "success": true,
  "message": "User has been disabled",
  "data": {
    "user_id": "2",
    "email": "user@example.com",
    "enabled": false
  }
}
```
    """,
    dependencies=[Depends(security)]
)
async def update_user_status_admin(
    user_id: str,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """Enable or disable a user (admin only)"""
    try:
        if not auth.is_system_admin:
            raise HTTPException(
                status_code=403,
                detail="Administrator privileges required"
            )

        # Get the request body to extract the enabled status
        data = await read_object(request)
        enabled = data.get('enabled')

        if enabled is None:
            raise HTTPException(
                status_code=400,
                detail="'enabled' field is required in request body (true/false)"
            )

        if not isinstance(enabled, bool):
            raise HTTPException(
                status_code=400,
                detail="'enabled' field must be a boolean (true/false)"
            )

        # Get the user from LAMB database to get their email
        db_manager = current().LambDatabaseManager()
        user = db_manager.get_creator_user_by_id(int(user_id))

        if not user:
            raise HTTPException(
                status_code=404,
                detail=f"User with ID {user_id} not found"
            )

        # Prevent users from disabling themselves
        current_user = auth.user
        if current_user and current_user.get('email') == user.get('user_email') and not enabled:
            raise HTTPException(
                status_code=403,
                detail="You cannot disable your own account. Please ask another administrator to disable your account if needed."
            )

        change_status = db_manager.enable_user if enabled else db_manager.disable_user
        if db_manager.is_user_enabled(user_id) != enabled and not change_status(user_id):
            raise HTTPException(
                status_code=500,
                detail="Failed to update user status"
            )

        status_text = "enabled" if enabled else "disabled"
        logger.info(
            f"Admin updated user {user.get('user_email')} (ID: {user_id}) status to {status_text}")

        return {
            "success": True,
            "message": f"User has been {status_text}",
            "data": {
                "user_id": user_id,
                "email": user.get('user_email'),
                "enabled": enabled
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating user status: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Server error: {str(e)}")


@accounts.delete(
    "/admin/users/{user_id}",
    tags=["User Management"],
    summary="Delete Disabled User",
    description="""Delete a user account (admin only). For safety, the user must:
1. Be disabled (enabled=false) before deletion
2. Have no assistants or knowledge bases

This prevents accidental deletion and ensures resources are properly handled.

Example Request (Delete disabled user ID 2):
```bash
curl -X DELETE 'http://localhost:8000/creator/admin/users/2' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "success": true,
  "message": "User deleted successfully",
  "data": {
    "user_id": "2"
  }
}
```

Example Error (User not disabled):
```json
{
  "detail": "User must be disabled before deletion"
}
```

Example Error (User has dependencies):
```json
{
  "detail": "User has dependencies: 3 assistant(s), 2 knowledge base(s). Please delete or reassign these resources first."
}
```
    """,
    dependencies=[Depends(security)]
)
async def delete_user_admin(
    user_id: str,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """Delete a disabled user with no dependencies (admin only)"""
    try:
        if not auth.is_system_admin:
            raise HTTPException(
                status_code=403,
                detail="Administrator privileges required"
            )

        # Prevent users from deleting themselves
        current_user = auth.user
        if current_user and str(current_user.get('id')) == user_id:
            raise HTTPException(
                status_code=403,
                detail="You cannot delete your own account"
            )

        # Attempt safe deletion
        db_manager = current().LambDatabaseManager()
        success, error_message = db_manager.delete_user_safe(int(user_id))

        if not success:
            raise HTTPException(
                status_code=400,
                detail=error_message or "Failed to delete user"
            )

        logger.info(f"Admin successfully deleted user ID: {user_id}")

        return {
            "success": True,
            "message": "User deleted successfully",
            "data": {
                "user_id": user_id
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting user: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Server error: {str(e)}")


@accounts.get(
    "/admin/users/{user_id}/dependencies",
    tags=["User Management"],
    summary="Check User Dependencies",
    description="""Check if a user has any dependencies (assistants or knowledge bases).
Useful for determining if a user can be safely deleted.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/users/2/dependencies' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Response (User has dependencies):
```json
{
  "has_dependencies": true,
  "assistant_count": 3,
  "kb_count": 2,
  "assistants": [
    {"id": 1, "name": "Math Tutor"},
    {"id": 2, "name": "Writing Assistant"},
    {"id": 3, "name": "Science Helper"}
  ],
  "kbs": [
    {"id": "uuid-123", "name": "Course Materials"},
    {"id": "uuid-456", "name": "Research Papers"}
  ]
}
```

Example Response (User has no dependencies):
```json
{
  "has_dependencies": false,
  "assistant_count": 0,
  "kb_count": 0,
  "assistants": [],
  "kbs": []
}
```
    """,
    dependencies=[Depends(security)]
)
async def check_user_dependencies_admin(
    user_id: str,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """Check if a user has any dependencies (admin only)"""
    try:
        if not auth.is_system_admin:
            raise HTTPException(
                status_code=403,
                detail="Administrator privileges required"
            )

        # Check dependencies
        db_manager = current().LambDatabaseManager()
        dependencies = db_manager.check_user_dependencies(int(user_id))

        return dependencies

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error checking user dependencies: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Server error: {str(e)}")
