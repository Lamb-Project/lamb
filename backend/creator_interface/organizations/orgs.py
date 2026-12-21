"""Create, list, update and remove organizations and their memberships."""

from fastapi import APIRouter, HTTPException, Depends, Query, Request
from typing import List, Optional
from .common import current, logger, security
from .schemas import (
    OrganizationCreate,
    OrganizationCreateEnhanced,
    SystemOrgUser,
    OrganizationUpdate,
    OrganizationResponse,
    ErrorResponse,
    UpdateMemberRole,
)
from .views import sanitize_org_config, sanitize_organization, sanitize_organizations_list


router = APIRouter()


@router.get(
    "/organizations/list",
    tags=["Organization Management"],
    summary="List Organizations for User Assignment (Admin Only)",
    description="""Retrieves a simplified list of organizations for user assignment dropdowns. Requires admin privileges.""",
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Successfully retrieved organizations list."},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"}
    }
)
async def list_organizations_for_users(request: Request):
    """List organizations for user assignment (admin only)"""
    school = current()
    try:
        await school.verify_admin_access(request)

        organizations = school.db_manager.list_organizations()

        # Format for dropdown use
        org_list = []
        for org in organizations:
            org_list.append({
                "id": org["id"],
                "name": org["name"],
                "slug": org["slug"],
                "is_system": org.get("is_system", False)
            })

        return {
            "success": True,
            "data": org_list
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing organizations for users: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/organizations/system/users",
    tags=["Organization Management"],
    summary="List System Organization Users (Admin Only)",
    description="""List all users from the system organization ('lamb') for admin assignment to new organizations.
\x20\x20\x20\x20
Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/organizations/system/users' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
[
  {
    "id": 1,
    "email": "admin@lamb.com",
    "name": "System Admin",
    "role": "admin",
    "joined_at": 1678886400
  },
  {
    "id": 2,
    "email": "user@lamb.com",\x20
    "name": "John Doe",
    "role": "member",
    "joined_at": 1678886500
  }
]
```
    """,
    response_model=List[SystemOrgUser],
    dependencies=[Depends(security)],
    responses={
        200: {"model": List[SystemOrgUser], "description": "List of system organization users"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def list_system_org_users(request: Request):
    """List all users from the system organization for admin assignment"""
    school = current()
    try:
        await school.verify_admin_access(request)

        users = school.db_manager.get_system_org_users()
        return [
            SystemOrgUser(
                id=user['id'],
                email=user['email'],
                name=user['name'],
                role=user['role'],
                joined_at=user['joined_at']
            )
            for user in users
        ]

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing system org users: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/organizations",
    tags=["Organization Management"],
    summary="List All Organizations (Admin Only)",
    description="""List all organizations in the system. Requires admin privileges.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/organizations' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
[
  {
    "id": 1,
    "slug": "lamb",
    "name": "LAMB System Organization",
    "is_system": true,
    "status": "active",
    "config": {
      "version": "1.0",
      "setups": {
        "default": {
          "name": "System Default",
          "providers": {...}
        }
      }
    },
    "created_at": 1678886400,
    "updated_at": 1678886400
  }
]
```
    """,
    response_model=List[OrganizationResponse],
    dependencies=[Depends(security)],
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def list_organizations(
    request: Request,
    status: Optional[str] = Query(None, description="Filter by status")
):
    """List all organizations (admin only)"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Call database manager directly (same as core function)
        logger.info(f"Listing organizations with status filter: {status}")
        organizations = school.db_manager.list_organizations(status=status)
        # SECURITY: Sanitize all organization configs before sending to frontend
        return sanitize_organizations_list(organizations)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing organizations: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/organizations",
    tags=["Organization Management"],
    summary="Create Organization (Admin Only)",
    description="""Create a new organization. Requires admin privileges.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/organizations' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "slug": "engineering",
  "name": "Engineering Department",
  "config": {
    "version": "1.0",
    "setups": {
      "default": {
        "name": "Default Setup",
        "providers": {}
      }
    },
    "features": {
      "rag_enabled": true
    }
  }
}'
```

Example Success Response:
```json
{
  "id": 2,
  "slug": "engineering",
  "name": "Engineering Department",
  "is_system": false,
  "status": "active",
  "config": {...},
  "created_at": 1678886400,
  "updated_at": 1678886400
}
```
    """,
    response_model=OrganizationResponse,
    dependencies=[Depends(security)],
    responses={
        201: {"model": OrganizationResponse, "description": "Organization created successfully"},
        400: {"model": ErrorResponse, "description": "Invalid input or organization already exists"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def create_organization(
    request: Request,
    org_data: OrganizationCreate
):
    """Create a new organization (admin only)"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Call database manager directly (same as core function)
        logger.info(f"Creating organization: {org_data.slug}")

        # Check if slug already exists
        existing = school.db_manager.get_organization_by_slug(org_data.slug)
        if existing:
            raise HTTPException(status_code=400, detail=f"Organization with slug '{org_data.slug}' already exists")

        # Create organization
        org_id = school.db_manager.create_organization(
            slug=org_data.slug,
            name=org_data.name,
            config=org_data.config
        )

        if not org_id:
            raise HTTPException(status_code=500, detail="Failed to create organization")

        # Get created organization
        org = school.db_manager.get_organization_by_id(org_id)
        # SECURITY: Sanitize config before sending to frontend
        return sanitize_organization(org)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating organization: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/organizations/enhanced",
    tags=["Organization Management"],
    summary="Create Organization with Admin Assignment (Admin Only)",
    description="""Create a new organization with admin user assignment and signup configuration.
    This endpoint copies the system organization configuration as baseline and assigns a user from\x20
    the system organization as the new organization's admin.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/organizations/enhanced' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "slug": "engineering",
  "name": "Engineering Department",\x20
  "admin_user_id": 2,
  "signup_enabled": true,
  "signup_key": "eng-dept-2024",
  "use_system_baseline": true
}'
```

Example Success Response:
```json
{
  "id": 3,
  "slug": "engineering",
  "name": "Engineering Department",
  "is_system": false,
  "status": "active",
  "config": {
    "version": "1.0",
    "metadata": {
      "admin_user_id": 2,
      "admin_user_email": "john@lamb.com",
      "created_by_system_admin": true
    },
    "features": {
      "signup_enabled": true,
      "signup_key": "eng-dept-2024"
    }
  },
  "created_at": 1678886400,
  "updated_at": 1678886400
}
```
    """,
    response_model=OrganizationResponse,
    dependencies=[Depends(security)],
    responses={
        201: {"model": OrganizationResponse, "description": "Organization created successfully with admin assigned"},
        400: {"model": ErrorResponse, "description": "Invalid input, signup key exists, or user not in system org"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def create_organization_enhanced(
    request: Request,
    org_data: OrganizationCreateEnhanced
):
    """Create a new organization with optional admin user assignment and signup configuration"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Validate signup key if provided
        if org_data.signup_key:
            is_valid, error_msg = school.db_manager.validate_signup_key_format(org_data.signup_key)
            if not is_valid:
                raise HTTPException(status_code=400, detail=f"Invalid signup key: {error_msg}")

            if not school.db_manager.validate_signup_key_uniqueness(org_data.signup_key):
                raise HTTPException(status_code=400, detail=f"Signup key '{org_data.signup_key}' already exists")

        # Check if organization slug already exists
        existing = school.db_manager.get_organization_by_slug(org_data.slug)
        if existing:
            raise HTTPException(status_code=400, detail=f"Organization with slug '{org_data.slug}' already exists")

        # If admin_user_id is provided, validate the user
        if org_data.admin_user_id is not None:
            admin_user = school.db_manager.get_creator_user_by_id(org_data.admin_user_id)
            if admin_user:
                system_org = school.db_manager.get_organization_by_slug("lamb")
                if system_org:
                    current_role = school.db_manager.get_user_organization_role(org_data.admin_user_id, system_org['id'])
                    if current_role == "admin":
                        raise HTTPException(
                            status_code=400,
                            detail="System administrators cannot be assigned to new organizations. They must remain in the system organization to manage it."
                        )

        # Create organization (with or without admin assignment)
        org_id = school.db_manager.create_organization_with_admin(
            slug=org_data.slug,
            name=org_data.name,
            admin_user_id=org_data.admin_user_id,
            signup_enabled=org_data.signup_enabled,
            signup_key=org_data.signup_key,
            use_system_baseline=org_data.use_system_baseline,
            config=org_data.config
        )

        if not org_id:
            raise HTTPException(status_code=500, detail="Failed to create organization")

        # Get created organization and return
        org = school.db_manager.get_organization_by_id(org_id)
        if not org:
            raise HTTPException(status_code=500, detail="Organization created but could not retrieve details")

        # SECURITY: Sanitize config before sending to frontend
        return OrganizationResponse(
            id=org['id'],
            slug=org['slug'],
            name=org['name'],
            is_system=org['is_system'],
            status=org['status'],
            config=sanitize_org_config(org['config']),
            created_at=org['created_at'],
            updated_at=org['updated_at']
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating enhanced organization: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/organizations/{slug}/members/{user_id}/role",
    tags=["Organization Management"],
    summary="Update Organization Member Role (System Admin Only)",
    description="""Promote or demote a user's role within an organization. Only system administrators can use this endpoint.

Any user type (including LTI Creator users) can be promoted to organization admin.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/organizations/engineering/members/5/role' \\
-H 'Authorization: Bearer <system_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{"role": "admin"}'
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Role updated successfully"},
        400: {"model": ErrorResponse, "description": "Invalid role or user not in organization"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "System admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization or user not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def update_member_role(
    request: Request,
    slug: str,
    user_id: int,
    role_data: UpdateMemberRole
):
    """Update a user's role in an organization. System admin only."""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Validate role value
        valid_roles = ["admin", "member"]
        if role_data.role not in valid_roles:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid role '{role_data.role}'. Must be one of: {', '.join(valid_roles)}"
            )

        # Get organization
        organization = school.db_manager.get_organization_by_slug(slug)
        if not organization:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        if organization.get('is_system'):
            raise HTTPException(
                status_code=400,
                detail="Cannot modify roles in the system organization through this endpoint"
            )

        # Get user and verify they belong to this organization
        user = school.db_manager.get_creator_user_by_id(user_id)
        if not user:
            raise HTTPException(status_code=404, detail=f"User with id {user_id} not found")

        if user['organization_id'] != organization['id']:
            raise HTTPException(
                status_code=400,
                detail=f"User {user_id} does not belong to organization '{slug}'"
            )

        # Assign the new role
        success = school.db_manager.assign_organization_role(
            organization_id=organization['id'],
            user_id=user_id,
            role=role_data.role
        )

        if not success:
            raise HTTPException(status_code=500, detail="Failed to update user role")

        logger.info(
            f"System admin updated user {user_id} ({user['user_email']}) role to '{role_data.role}' "
            f"in organization '{slug}'"
        )

        return {
            "success": True,
            "user_id": user_id,
            "organization_slug": slug,
            "new_role": role_data.role,
            "message": f"User role updated to '{role_data.role}' successfully"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating member role: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/organizations/{slug}",
    tags=["Organization Management"],
    summary="Get Organization Details",
    description="""Get details of a specific organization by slug.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/organizations/engineering' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "id": 2,
  "slug": "engineering",
  "name": "Engineering Department",
  "is_system": false,
  "status": "active",
  "config": {
    "version": "1.0",
    "setups": {...},
    "features": {...},
    "limits": {...}
  },
  "created_at": 1678886400,
  "updated_at": 1678886400
}
```
    """,
    response_model=OrganizationResponse,
    dependencies=[Depends(security)],
    responses={
        200: {"model": OrganizationResponse, "description": "Organization details retrieved"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def get_organization(
    request: Request,
    slug: str
):
    """Get organization details by slug"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Call database manager directly (same as core function)
        logger.info(f"Getting organization by slug: {slug}")
        org = school.db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # SECURITY: Sanitize config before sending to frontend
        return sanitize_organization(org)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting organization: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/organizations/{slug}",
    tags=["Organization Management"],
    summary="Update Organization",
    description="""Update an organization's details. Requires admin privileges.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/organizations/engineering' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "name": "Updated Engineering Department",
  "status": "active"
}'
```

Example Success Response:
```json
{
  "id": 2,
  "slug": "engineering",
  "name": "Updated Engineering Department",
  "is_system": false,
  "status": "active",
  "config": {...},
  "created_at": 1678886400,
  "updated_at": 1678887000
}
```
    """,
    response_model=OrganizationResponse,
    dependencies=[Depends(security)],
    responses={
        200: {"model": OrganizationResponse, "description": "Organization updated successfully"},
        400: {"model": ErrorResponse, "description": "Invalid input"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def update_organization(
    request: Request,
    slug: str,
    update_data: OrganizationUpdate
):
    """Update organization details (admin only)"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Call database manager directly (similar to core function)
        logger.info(f"Updating organization: {slug}")

        # Get organization
        org = school.db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # Check if it's a system organization
        if org['is_system'] and update_data.status:
            raise HTTPException(status_code=400, detail="Cannot change status of system organization")

        # Update organization (only send non-None fields)
        update_dict = {k: v for k, v in update_data.dict().items() if v is not None}
        success = school.db_manager.update_organization(
            org_id=org['id'],
            name=update_dict.get('name'),
            status=update_dict.get('status'),
            config=update_dict.get('config')
        )

        if not success:
            raise HTTPException(status_code=500, detail="Failed to update organization")

        # Get updated organization
        updated_org = school.db_manager.get_organization_by_id(org['id'])
        # SECURITY: Sanitize config before sending to frontend
        return sanitize_organization(updated_org)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating organization: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete(
    "/organizations/{slug}",
    tags=["Organization Management"],
    summary="Delete Organization",
    description="""Delete an organization. Cannot delete system organization. Requires admin privileges.

Example Request:
```bash
curl -X DELETE 'http://localhost:8000/creator/admin/organizations/engineering' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "message": "Organization 'engineering' deleted successfully"
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Organization deleted successfully"},
        400: {"model": ErrorResponse, "description": "Cannot delete system organization"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def delete_organization(
    request: Request,
    slug: str
):
    """Delete organization (admin only, cannot delete system org)"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Call database manager directly (same as core function)
        logger.info(f"Deleting organization: {slug}")

        # Get organization
        org = school.db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # Check if it's a system organization
        if org['is_system']:
            raise HTTPException(status_code=400, detail="Cannot delete system organization")

        # Delete organization
        success = school.db_manager.delete_organization(org['id'])
        if not success:
            raise HTTPException(status_code=500, detail="Failed to delete organization")

        return {"message": f"Organization '{slug}' deleted successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting organization: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
