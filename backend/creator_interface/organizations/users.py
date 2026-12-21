"""Manage school members and enable or disable selected accounts."""

from lamb.moodle.connection import public_user_config
from fastapi import APIRouter, HTTPException, Depends, Request
from typing import List, Optional
import json, time
from schemas import BulkUserActionRequest
from lamb.completions import image_access
from .common import current, logger, security
from .schemas import OrgAdminUserCreate, OrgAdminUserUpdate, OrgAdminPasswordChange, OrgUserResponse
from .authz import is_protected_from, refuse_system_administrator_target


router = APIRouter()


@router.get(
    "/org-admin/users",
    tags=["Organization Admin - User Management"],
    summary="List Organization Users",
    description="""List all users in the organization. Only accessible by organization admins.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/users' \\
-H 'Authorization: Bearer <org_admin_token>'
```
    """,
    dependencies=[Depends(security)],
    response_model=List[OrgUserResponse]
)
async def list_organization_users(request: Request, org: Optional[str] = None):
    """List all users in the organization"""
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

        users = school.db_manager.get_organization_users(org_id)
        default_images = image_access.default_access(image_access.google(admin_info['organization'].get('config') or {}))
        user_responses = []
        for user in users:
            # Parse user_config from JSON string if needed
            raw_config = user.get('user_config', {})
            if isinstance(raw_config, str):
                try:
                    user_config = json.loads(raw_config) if raw_config else {}
                except (json.JSONDecodeError, TypeError):
                    user_config = {}
            else:
                user_config = raw_config if raw_config else {}

            user_responses.append(OrgUserResponse(
                image_access=image_access.override(user_config, org_id), image_default=default_images,
                id=user['id'],
                email=user['email'],
                name=user['name'],
                enabled=bool(user["enabled"]),
                created_at=user.get('joined_at', 0),
                role=user.get('role', 'member'),
                user_type=user.get('user_type', 'creator'),
                auth_provider=user.get('auth_provider', 'password'),
                lti_user_id=user.get('lti_user_id'),
                user_config=public_user_config(user_config)
            ))

        return user_responses

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing organization users: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/org-admin/users",
    tags=["Organization Admin - User Management"],
    summary="Create Organization User",
    description="""Create a new user in the organization. Only accessible by organization admins.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/org-admin/users' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "email": "newuser@example.com",
  "name": "New User",
  "password": "securepassword123",
  "enabled": true
}'
```
    """,
    dependencies=[Depends(security)],
    response_model=OrgUserResponse
)
async def create_organization_user(request: Request, user_data: OrgAdminUserCreate, org: Optional[str] = None):
    """Create a new user in the organization"""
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

        # Create user with organization assignment
        user_id = school.db_manager.create_creator_user(
            user_email=user_data.email,
            user_name=user_data.name,
            password=user_data.password,
            organization_id=org_id,
            user_type=user_data.user_type
        )

        if not user_id:
            raise HTTPException(status_code=400, detail="Failed to create user")

        # Assign member role
        if not school.db_manager.assign_organization_role(org_id, user_id, "member"):
            logger.warning(f"Failed to assign member role to user {user_id}")

        # Set enabled status if needed
        if not user_data.enabled and not school.db_manager.disable_user(user_id):
            raise HTTPException(500, "Failed to disable user")

        return OrgUserResponse(
            id=user_id,
            email=user_data.email,
            name=user_data.name,
            enabled=user_data.enabled,
            created_at=int(time.time()),
            role="member"
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating organization user: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/org-admin/users/{user_id}",
    tags=["Organization Admin - User Management"],
    summary="Update Organization User",
    description="""Update a user in the organization. Only accessible by organization admins.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/users/123' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "name": "Updated Name",
  "enabled": false
}'
```
    """,
    dependencies=[Depends(security)]
)
async def update_organization_user(request: Request, user_id: int, user_data: OrgAdminUserUpdate, org: Optional[str] = None):
    """Update a user in the organization"""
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

        # Verify user belongs to this organization
        user = school.db_manager.get_creator_user_by_id(user_id)
        if not user or user.get('organization_id') != org_id:
            raise HTTPException(status_code=404, detail="User not found in this organization")
        refuse_system_administrator_target(admin_info, user)

        # Update the user’s display name in LAMB.
        if user_data.name is not None:
            name = user_data.name.strip()
            if not name or len(name) > 255:
                raise HTTPException(status_code=422, detail="The name must have between 1 and 255 characters")
            if not school.db_manager.update_creator_user_name(user_id, name):
                raise HTTPException(status_code=500, detail="Failed to update user name")

        # Update enabled status if provided
        if user_data.enabled is not None:
            # Prevent users from disabling themselves
            current_user_email = admin_info.get('user_email')
            if user.get('user_email') == current_user_email and not user_data.enabled:
                raise HTTPException(
                    status_code=403,
                    detail="You cannot disable your own account. Please ask another administrator to disable your account if needed."
                )

            change_status = school.db_manager.enable_user if user_data.enabled else school.db_manager.disable_user
            if school.db_manager.is_user_enabled(user_id) != user_data.enabled and not change_status(user_id):
                logger.error(f"Failed to update enabled status for user {user.get('user_email')}")
                raise HTTPException(status_code=500, detail="Failed to update user status")

        return {"message": "User updated successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating organization user: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/org-admin/users/{user_id}/password",
    tags=["Organization Admin - User Management"],
    summary="Change User Password",
    description="""Change password for a user in the organization. Only accessible by organization admins.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/org-admin/users/123/password' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "new_password": "newsecurepassword123"
}'
```
    """,
    dependencies=[Depends(security)]
)
async def change_user_password(request: Request, user_id: int, password_data: OrgAdminPasswordChange, org: Optional[str] = None):
    """Change password for a user in the organization"""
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

        # Verify user belongs to this organization
        user = school.db_manager.get_creator_user_by_id(user_id)
        if not user or user.get('organization_id') != org_id:
            raise HTTPException(status_code=404, detail="User not found in this organization")
        refuse_system_administrator_target(admin_info, user)

        # Change password using UserCreatorManager (same as system admin)
        from ..user_creator import UserCreatorManager
        user_creator = UserCreatorManager()
        user_email = user.get('user_email')  # Fix: use 'user_email' key from database
        result = await user_creator.update_user_password(user_email, password_data.new_password)

        if not result["success"]:
            logger.error(f"Failed to update password for user {user_email}: {result.get('error')}")
            raise HTTPException(status_code=500, detail=result.get('error', 'Failed to update user password'))

        logger.info(f"Organization admin {admin_info.get('user_email')} changed password for user {user_email}")
        return {"message": "Password changed successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error changing user password: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete(
    "/org-admin/users/{user_id}",
    tags=["Organization Admin - User Management"],
    summary="Delete Organization User",
    description="""Delete a user from the organization. Only accessible by organization admins.
\x20\x20\x20\x20
    This permanently removes the user from both the LAMB database and the authentication system.
    The user cannot be an organization admin/owner, and admins cannot delete themselves.

Example Request:
```bash
curl -X DELETE 'http://localhost:8000/creator/admin/org-admin/users/123' \\
-H 'Authorization: Bearer <org_admin_token>'
```
    """,
    dependencies=[Depends(security)]
)
async def delete_organization_user(request: Request, user_id: int, org: Optional[str] = None):
    """Delete a user from the organization"""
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

        # Verify user belongs to this organization
        user = school.db_manager.get_creator_user_by_id(user_id)
        if not user or user.get('organization_id') != org_id:
            raise HTTPException(status_code=404, detail="User not found in this organization")
        refuse_system_administrator_target(admin_info, user)

        user_email = user.get('user_email')

        # Prevent users from deleting themselves
        current_user_email = admin_info.get('user_email')
        if user_email == current_user_email:
            raise HTTPException(
                status_code=403,
                detail="You cannot delete your own account. Please ask another administrator to delete your account if needed."
            )

        # Check if the user is an admin/owner of this organization
        user_role = school.db_manager.get_user_organization_role(user_id, org_id)
        if user_role in ['owner', 'admin']:
            raise HTTPException(
                status_code=403,
                detail="Cannot delete an organization admin or owner. Please remove their admin privileges first."
            )


        # Delete user from LAMB database
        if not school.db_manager.delete_creator_user(user_id):
            logger.error(f"Failed to delete user {user_email} from LAMB database")
            raise HTTPException(status_code=500, detail="Failed to delete user from LAMB database")

        logger.info(f"Organization admin {current_user_email} deleted user {user_email} (ID: {user_id}) from organization {org_id}")
        return {"message": f"User {user_email} has been permanently deleted"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting organization user: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/org-admin/users/enable-bulk",
    tags=["Organization Admin - Bulk Operations"],
    summary="Bulk Enable Users",
    description="""Enable multiple user accounts at once. Only affects users\x20
    in the admin's organization.
\x20\x20\x20\x20
Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/org-admin/users/enable-bulk' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "user_ids": [1, 2, 3, 4, 5]
}'
```
    """,
    dependencies=[Depends(security)]
)
async def org_admin_bulk_enable_users(
    request: Request,
    action_data: BulkUserActionRequest,
    org: Optional[str] = None
):
    """Bulk enable users (org-admin version)"""
    school = current()
    from ..bulk_operations import log_bulk_operation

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
        admin_user_id = admin_info['user_id']
        admin_email = admin_info['user_email']

        # Validate request
        if not action_data.user_ids or len(action_data.user_ids) == 0:
            raise HTTPException(status_code=400, detail="No user IDs provided")

        if len(action_data.user_ids) > 500:
            raise HTTPException(status_code=400, detail="Maximum 500 users per operation")

        # Filter to only users in same organization
        valid_user_ids = []
        for user_id in action_data.user_ids:
            user = school.db_manager.get_creator_user_by_id(user_id)
            if user and user['organization_id'] == org_id and not is_protected_from(admin_info, user):
                valid_user_ids.append(user_id)

        if not valid_user_ids:
            raise HTTPException(
                status_code=400,
                detail="No valid users found in your organization"
            )

        # Execute bulk enable
        result = school.db_manager.enable_users_bulk(valid_user_ids)

        # Log the operation
        log_bulk_operation(
            db_manager=school.db_manager,
            organization_id=org_id,
            admin_user_id=admin_user_id,
            admin_email=admin_email,
            operation_type='user_activation',
            total_count=len(valid_user_ids),
            success_count=len(result['success']),
            failure_count=len(result['failed']),
            details={
                "user_ids": valid_user_ids,
                "results": result
            }
        )

        logger.info(
            f"Bulk enable by {admin_email}: "
            f"{len(result['success'])} enabled, "
            f"{len(result['failed'])} failed"
        )

        return {
            "success": True,
            "enabled": len(result['success']),
            "failed": len(result['failed']),
            "already_enabled": len(result['already_enabled']),
            "details": result
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in bulk enable: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/org-admin/users/disable-bulk",
    tags=["Organization Admin - Bulk Operations"],
    summary="Bulk Disable Users",
    description="""Disable multiple user accounts at once. Only affects users\x20
    in the admin's organization. Admin cannot disable themselves.
\x20\x20\x20\x20
Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/org-admin/users/disable-bulk' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "user_ids": [1, 2, 3, 4, 5]
}'
```
    """,
    dependencies=[Depends(security)]
)
async def org_admin_bulk_disable_users(
    request: Request,
    action_data: BulkUserActionRequest,
    org: Optional[str] = None
):
    """Bulk disable users (org-admin version)"""
    school = current()
    from ..bulk_operations import log_bulk_operation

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
        admin_user_id = admin_info['user_id']
        admin_email = admin_info['user_email']

        # Validate request
        if not action_data.user_ids or len(action_data.user_ids) == 0:
            raise HTTPException(status_code=400, detail="No user IDs provided")

        if len(action_data.user_ids) > 500:
            raise HTTPException(status_code=400, detail="Maximum 500 users per operation")

        # Remove self from list (prevent self-disable)
        user_ids_to_disable = [uid for uid in action_data.user_ids if uid != admin_user_id]

        if len(user_ids_to_disable) != len(action_data.user_ids):
            logger.warning(f"Removed self ({admin_user_id}) from bulk disable list")

        if not user_ids_to_disable:
            raise HTTPException(
                status_code=400,
                detail="Cannot disable yourself"
            )

        # Filter to only users in same organization
        valid_user_ids = []
        for user_id in user_ids_to_disable:
            user = school.db_manager.get_creator_user_by_id(user_id)
            if user and user['organization_id'] == org_id and not is_protected_from(admin_info, user):
                valid_user_ids.append(user_id)

        if not valid_user_ids:
            raise HTTPException(
                status_code=400,
                detail="No valid users found in your organization"
            )

        # Execute bulk disable
        result = school.db_manager.disable_users_bulk(valid_user_ids)

        # Log the operation
        log_bulk_operation(
            db_manager=school.db_manager,
            organization_id=org_id,
            admin_user_id=admin_user_id,
            admin_email=admin_email,
            operation_type='user_deactivation',
            total_count=len(valid_user_ids),
            success_count=len(result['success']),
            failure_count=len(result['failed']),
            details={
                "user_ids": valid_user_ids,
                "results": result
            }
        )

        logger.info(
            f"Bulk disable by {admin_email}: "
            f"{len(result['success'])} disabled, "
            f"{len(result['failed'])} failed"
        )

        return {
            "success": True,
            "disabled": len(result['success']),
            "failed": len(result['failed']),
            "already_disabled": len(result['already_disabled']),
            "details": result
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in bulk disable: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
