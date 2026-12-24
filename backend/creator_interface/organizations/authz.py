"""Shared organization access checks and school selection."""

from fastapi import HTTPException, Request
from typing import Dict, Any, Optional
from .common import current, logger


def get_user_organization_admin_info(auth_header: str) -> Optional[Dict[str, Any]]:
    """
    Get user information and check if they are an organization admin.
    Uses AuthContext internally for centralized auth resolution.
    Returns user info with organization admin details if authorized, None otherwise.
    """
    school = current()
    try:
        token = auth_header.replace("Bearer ", "") if auth_header and auth_header.startswith("Bearer ") else auth_header
        if not token:
            return None

        auth_ctx = school._build_auth_context(token)
        if not auth_ctx:
            return None

        creator_user = auth_ctx.user
        user_id = creator_user.get('id')
        if not user_id:
            return None

        # Check org admin via AuthContext
        if not auth_ctx.is_org_admin and not auth_ctx.is_system_admin:
            return None

        org_id = auth_ctx.organization.get('id')
        if not org_id:
            return None

        # Get organization details
        organization = school.db_manager.get_organization_by_id(org_id)
        if not organization:
            return None

        return {
            'user_id': user_id,
            'user_email': creator_user['email'],
            'user_name': creator_user['name'],
            'organization_id': org_id,
            'organization': organization,
            'role': 'admin'
        }
    except Exception as e:
        logger.error(f"Error checking organization admin authorization: {e}")
        return None


def is_organization_admin(auth_header: str, organization_id: Optional[int] = None) -> bool:
    """
    Check if user is an admin of their organization (or specific organization if provided)
    """
    admin_info = get_user_organization_admin_info(auth_header)
    if not admin_info:
        return False

    if organization_id and admin_info['organization_id'] != organization_id:
        return False

    return True


async def verify_organization_admin_access(request: Request, organization_id: Optional[int] = None) -> Dict[str, Any]:
    """
    Verify that the user has organization admin access.
    Uses _build_auth_context directly since this function is called manually (not via DI).
    Returns admin info if authorized, raises HTTPException otherwise.
    """
    school = current()
    try:
        auth_header = request.headers.get("Authorization", "")
        token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else auth_header
        auth = school._build_auth_context(token) if token else None
        if not auth:
            raise HTTPException(status_code=401, detail="Invalid authentication")
        creator_user = auth.user

        # First, check if user is a system administrator via AuthContext
        if auth.is_system_admin:

            # If organization_id is specified, get that organization, otherwise use system org
            target_org_id = organization_id if organization_id else 1  # Default to system org
            organization = school.db_manager.get_organization_by_id(target_org_id)
            if not organization:
                raise HTTPException(status_code=404, detail="Organization not found")

            return {
                'user_id': creator_user.get('id'),
                'user_email': creator_user.get('email'),
                'user_name': creator_user.get('name'),
                'organization_id': target_org_id,
                'organization': organization,
                'role': 'system_admin'  # Indicate this is a system admin
            }

        # If not system admin, check for regular organization admin via AuthContext
        if not auth.is_org_admin:
            raise HTTPException(status_code=403, detail="Organization admin privileges required")

        user_org_id = auth.organization.get('id')
        if organization_id and user_org_id != organization_id:
            raise HTTPException(status_code=403, detail="Access denied for this organization")

        return {
            'user_id': creator_user.get('id'),
            'user_email': creator_user.get('email'),
            'user_name': creator_user.get('name'),
            'organization_id': user_org_id,
            'organization': auth.organization,
            'role': auth.organization_role
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error verifying organization admin access: {e}")
        raise HTTPException(status_code=500, detail="Authorization check failed")


def is_protected_from(admin_info: Dict[str, Any], user: Dict[str, Any]) -> bool:
    """True when the caller is an organization admin and the target is a system administrator.

    System administrators belong to the system organization, so that organization's admins meet
    them in every user route below. Managing these accounts requires system privileges.
    """
    school = current()
    if admin_info.get('role') == 'system_admin' or not user:
        return False
    # get_creator_user_by_id carries no role; the lookup by address does.
    account = school.db_manager.get_creator_user_by_email(user.get('user_email') or user.get('email') or '')
    return bool(account) and account.get('role') == 'admin'


def refuse_system_administrator_target(admin_info: Dict[str, Any], user: Dict[str, Any]) -> None:
    if is_protected_from(admin_info, user):
        raise HTTPException(status_code=403,
                            detail="Only a system administrator can change a system administrator's account")


async def verify_admin_access(request: Request) -> str:
    """Verify that the current user has admin access.
    Uses _build_auth_context directly since this function is called manually (not via DI).
    """
    school = current()
    auth_header = request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else auth_header
    auth = school._build_auth_context(token) if token else None
    if not auth:
        raise HTTPException(status_code=401, detail="Invalid authentication")
    auth.require_system_admin()
    # Return auth header for backward compatibility with callers that pass it to other functions
    return auth_header


async def _settings_admin(request: Request, org: Optional[str]):
    school = current()
    target_org_id = None
    if org:
        target_organization = school.db_manager.get_organization_by_slug(org)
        if not target_organization:
            raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
        target_org_id = target_organization['id']
    return await school.verify_organization_admin_access(request, target_org_id)


async def _agent_settings_admin(request, org):
    school = current()
    target = school.db_manager.get_organization_by_slug(org) if org else None
    if org and not target:
        raise HTTPException(404, 'Organization not found')
    return await school.verify_organization_admin_access(request, target['id'] if target else None)
