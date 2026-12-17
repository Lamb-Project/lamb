"""
Organization management router for creator interface
Provides admin endpoints to manage organizations through the creator interface
"""

import sqlite3

from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from lamb.services.assistant_usage import add_profile_usage, assistant_usage
from lamb.teams import team_owner
from lamb.moodle.connection import public_user_config
from fastapi import APIRouter, HTTPException, Depends, Query, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field, StrictBool
from typing import List, Dict, Any, Optional, Literal
import httpx
import json
import time
from datetime import datetime
from creator_interface.request_data import invalid, read_object, text_fields
from lamb.auth_context import AuthContext, get_auth_context, _build_auth_context
import config
from lamb.database_manager import LambDatabaseManager
from lamb.organization_migration import MigrationConflict
from lamb.logging_config import get_logger
from lamb.completions import ollama_context
from lamb.services import OrganizationService
from creator_interface.assistant_defaults import read_defaults, require_defaults_admin
from schemas import BulkUserActionRequest

from creator_interface.creator_move_router import router as creator_move_router

# Initialize router
from . import image_settings
from lamb.attachment_rules import site_ceiling
from lamb.completions import image_access

router = APIRouter()
router.include_router(creator_move_router)
security = HTTPBearer()

# Initialize database manager
db_manager = LambDatabaseManager()

# Set up logger for organization router
logger = get_logger(__name__, component="API")

# Get configuration
# Use LAMB_BACKEND_HOST for internal server-to-server requests
PIPELINES_HOST = config.LAMB_BACKEND_HOST
LAMB_BEARER_TOKEN = config.LAMB_BEARER_TOKEN

# Organization Admin Authorization Helpers
def get_user_organization_admin_info(auth_header: str) -> Optional[Dict[str, Any]]:
    """
    Get user information and check if they are an organization admin.
    Uses AuthContext internally for centralized auth resolution.
    Returns user info with organization admin details if authorized, None otherwise.
    """
    try:
        token = auth_header.replace("Bearer ", "") if auth_header and auth_header.startswith("Bearer ") else auth_header
        if not token:
            return None
        
        auth_ctx = _build_auth_context(token)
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
        organization = db_manager.get_organization_by_id(org_id)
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
    try:
        auth_header = request.headers.get("Authorization", "")
        token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else auth_header
        auth = _build_auth_context(token) if token else None
        if not auth:
            raise HTTPException(status_code=401, detail="Invalid authentication")
        creator_user = auth.user
        
        # First, check if user is a system administrator via AuthContext
        if auth.is_system_admin:
            
            # If organization_id is specified, get that organization, otherwise use system org
            target_org_id = organization_id if organization_id else 1  # Default to system org
            organization = db_manager.get_organization_by_id(target_org_id)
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
    them in every user route below. Resetting the password of one made the caller a system
    administrator (review of 13 December 2026).
    """
    if admin_info.get('role') == 'system_admin' or not user:
        return False
    # get_creator_user_by_id carries no role; the lookup by address does.
    account = db_manager.get_creator_user_by_email(user.get('user_email') or user.get('email') or '')
    return bool(account) and account.get('role') == 'admin'


def refuse_system_administrator_target(admin_info: Dict[str, Any], user: Dict[str, Any]) -> None:
    if is_protected_from(admin_info, user):
        raise HTTPException(status_code=403,
                            detail="Only a system administrator can change a system administrator's account")


# Pydantic models for API requests/responses
class OrganizationCreate(BaseModel):
    slug: str = Field(..., description="URL-friendly unique identifier")
    name: str = Field(..., description="Organization display name")
    config: Optional[Dict[str, Any]] = Field(None, description="Organization configuration")

class OrganizationCreateEnhanced(BaseModel):
    slug: str = Field(..., description="URL-friendly unique identifier")
    name: str = Field(..., description="Organization display name")
    admin_user_id: Optional[int] = Field(None, description="ID of user from system org to become org admin (optional — org can be created without an admin)")
    signup_enabled: bool = Field(False, description="Whether signup is enabled for this organization")
    signup_key: Optional[str] = Field(None, description="Unique signup key for organization-specific signup")
    use_system_baseline: bool = Field(True, description="Whether to copy system org config as baseline")
    config: Optional[Dict[str, Any]] = Field(None, description="Custom configuration (overrides system baseline)")

class SystemOrgUser(BaseModel):
    id: int
    email: str
    name: str
    role: str
    joined_at: int

class OrganizationUpdate(BaseModel):
    name: Optional[str] = Field(None, description="Organization display name")
    status: Optional[str] = Field(None, description="Organization status")
    config: Optional[Dict[str, Any]] = Field(None, description="Organization configuration")

class OrganizationResponse(BaseModel):
    id: int
    slug: str
    name: str
    is_system: bool
    status: str
    config: Dict[str, Any]
    created_at: int
    updated_at: int

class UserWithRole(BaseModel):
    id: int
    email: str
    name: str
    role: str
    joined_at: int

class OrganizationUsage(BaseModel):
    limits: Dict[str, Any]
    current: Dict[str, Any]
    organization: Dict[str, Any]

class ErrorResponse(BaseModel):
    detail: str

# Helper function to verify admin privileges
async def verify_admin_access(request: Request) -> str:
    """Verify that the current user has admin access.
    Uses _build_auth_context directly since this function is called manually (not via DI).
    """
    auth_header = request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else auth_header
    auth = _build_auth_context(token) if token else None
    if not auth:
        raise HTTPException(status_code=401, detail="Invalid authentication")
    auth.require_system_admin()
    # Return auth header for backward compatibility with callers that pass it to other functions
    return auth_header


# Configuration returned to the admin UI retains its shape and key status flags.
_CONFIGURED_FLAGS = {"api_key", "apikey", "api_token", "signup_key"}
_PRIVATE_CONFIG_FIELDS = _CONFIGURED_FLAGS | {
    "authorization", "credentials", "external_service_keys", "headers",
    "consumer_key", "private_key", "access_key", "secret_key",
}


def sanitize_org_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """Remove stored credentials from the admin UI's configuration view."""
    def sanitize(value):
        if isinstance(value, list):
            return [sanitize(item) for item in value]
        if not isinstance(value, dict):
            return value

        safe = {}
        for key, item in value.items():
            field = key.lower().replace("-", "_")
            if field in _CONFIGURED_FLAGS:
                safe[f"{key}_configured"] = bool(item)
            elif field not in _PRIVATE_CONFIG_FIELDS and not field.endswith(
                ("token", "secret", "password", "api_key", "apikey", "private_key", "_secret_key", "_admin_key")
            ):
                safe[key] = sanitize(item)
        return safe

    return sanitize(config)


# Export only explicitly supported settings. A mapping describes fixed fields,
# a one-element list describes a list, and a type or tuple of types describes a scalar.
_MODEL_SELECTION = {"provider": str, "model": str}
_PROVIDER_EXPORT = {"enabled": bool, "models": [str], "default_model": str}
_KB_EXPORT = {
    "embedding_model": str,
    "collection_defaults": {"chunk_size": int, "chunk_overlap": int},
}
_ORGANIZATION_EXPORT = {
    "version": str,
    "features": {
        "api_access": bool, "mcp_enabled": bool, "lti_publishing": bool,
        "rag_enabled": bool, "sharing_enabled": bool, "signup_enabled": bool,
    },
    "limits": {"usage": {
        "tokens_per_month": int, "max_assistants": int,
        "max_assistants_per_user": int, "storage_gb": (int, float),
    }},
    "metadata": {"created_from_system": bool, "system_managed": bool},
    "assistant_defaults": {
        "connector": str, "llm": str, "prompt_processor": str, "rag_processor": str,
    },
    "kb_server": _KB_EXPORT,
    "models": {"available": [str]},
}
_SETUP_EXPORT = {
    "name": str, "is_default": bool, "global_default_model": _MODEL_SELECTION,
    "small_fast_model": _MODEL_SELECTION, "knowledge_base": _KB_EXPORT,
    "library": {"allowed_import_plugins": [str]},
    "providers": {name: _PROVIDER_EXPORT for name in (
        "openai", "ollama", "anthropic", "google", "openrouter", "llm",
    )},
}


def _export_fields(value, fields):
    if not isinstance(value, dict):
        return {}

    output = {}
    for key, schema in fields.items():
        field = value.get(key)
        if isinstance(schema, dict) and isinstance(field, dict):
            output[key] = _export_fields(field, schema)
        elif isinstance(schema, list) and isinstance(field, list):
            output[key] = [item for item in field if type(item) is schema[0]]
        elif type(field) in (schema if isinstance(schema, tuple) else (schema,)):
            output[key] = field
    return output


def export_org_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """Project saved settings onto the public export format."""
    exported = _export_fields(config, _ORGANIZATION_EXPORT)
    setups = config.get("setups") if isinstance(config, dict) else None
    if isinstance(setups, dict):
        exported["setups"] = {
            name: _export_fields(setup, _SETUP_EXPORT)
            for name, setup in setups.items()
            if isinstance(setup, dict)
        }
    return exported


def _kb_token(kb_url: str, kb_server: Dict[str, Any], organization: Dict[str, Any]) -> str:
    """The token for a request this router sends to an organization's KB server (lamb.kb_destination)."""
    from lamb import kb_destination
    return kb_destination.token_for(kb_url, (kb_server or {}).get('api_key'), (organization or {}).get('slug', '')) or ""


def sanitize_organization(org: Dict[str, Any]) -> Dict[str, Any]:
    """
    SECURITY: Sanitize a full organization object before sending to frontend.
    
    Args:
        org: Raw organization dict with config field
        
    Returns:
        Organization dict with sanitized config
    """
    import copy
    
    if not org or not isinstance(org, dict):
        return org
    
    safe_org = copy.deepcopy(org)
    
    if 'config' in safe_org:
        safe_org['config'] = sanitize_org_config(safe_org['config'])
    
    return safe_org


def sanitize_organizations_list(orgs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    SECURITY: Sanitize a list of organization objects.
    
    Args:
        orgs: List of raw organization dicts
        
    Returns:
        List of organization dicts with sanitized configs
    """
    return [sanitize_organization(org) for org in orgs]


# Organization CRUD endpoints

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
    try:
        await verify_admin_access(request)
        
        organizations = db_manager.list_organizations()
        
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
    "email": "user@lamb.com", 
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
    try:
        await verify_admin_access(request)
        
        users = db_manager.get_system_org_users()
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
    try:
        await verify_admin_access(request)
        
        # Call database manager directly (same as core function)
        logger.info(f"Listing organizations with status filter: {status}")
        organizations = db_manager.list_organizations(status=status)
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
    try:
        await verify_admin_access(request)
        
        # Call database manager directly (same as core function)
        logger.info(f"Creating organization: {org_data.slug}")

        # Check if slug already exists
        existing = db_manager.get_organization_by_slug(org_data.slug)
        if existing:
            raise HTTPException(status_code=400, detail=f"Organization with slug '{org_data.slug}' already exists")

        # Create organization
        org_id = db_manager.create_organization(
            slug=org_data.slug,
            name=org_data.name,
            config=org_data.config
        )

        if not org_id:
            raise HTTPException(status_code=500, detail="Failed to create organization")

        # Get created organization
        org = db_manager.get_organization_by_id(org_id)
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
    This endpoint copies the system organization configuration as baseline and assigns a user from 
    the system organization as the new organization's admin.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/organizations/enhanced' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "slug": "engineering",
  "name": "Engineering Department", 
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
    try:
        await verify_admin_access(request)
        
        # Validate signup key if provided
        if org_data.signup_key:
            is_valid, error_msg = db_manager.validate_signup_key_format(org_data.signup_key)
            if not is_valid:
                raise HTTPException(status_code=400, detail=f"Invalid signup key: {error_msg}")
            
            if not db_manager.validate_signup_key_uniqueness(org_data.signup_key):
                raise HTTPException(status_code=400, detail=f"Signup key '{org_data.signup_key}' already exists")
        
        # Check if organization slug already exists
        existing = db_manager.get_organization_by_slug(org_data.slug)
        if existing:
            raise HTTPException(status_code=400, detail=f"Organization with slug '{org_data.slug}' already exists")
        
        # If admin_user_id is provided, validate the user
        if org_data.admin_user_id is not None:
            admin_user = db_manager.get_creator_user_by_id(org_data.admin_user_id)
            if admin_user:
                system_org = db_manager.get_organization_by_slug("lamb")
                if system_org:
                    current_role = db_manager.get_user_organization_role(org_data.admin_user_id, system_org['id'])
                    if current_role == "admin":
                        raise HTTPException(
                            status_code=400, 
                            detail="System administrators cannot be assigned to new organizations. They must remain in the system organization to manage it."
                        )
        
        # Create organization (with or without admin assignment)
        org_id = db_manager.create_organization_with_admin(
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
        org = db_manager.get_organization_by_id(org_id)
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


# --- Organization Member Role Management (System Admin Only) ---

class UpdateMemberRole(BaseModel):
    role: str = Field(..., description="New role for the user: 'admin' or 'member'")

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
    try:
        await verify_admin_access(request)
        
        # Validate role value
        valid_roles = ["admin", "member"]
        if role_data.role not in valid_roles:
            raise HTTPException(
                status_code=400, 
                detail=f"Invalid role '{role_data.role}'. Must be one of: {', '.join(valid_roles)}"
            )
        
        # Get organization
        organization = db_manager.get_organization_by_slug(slug)
        if not organization:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")
        
        if organization.get('is_system'):
            raise HTTPException(
                status_code=400, 
                detail="Cannot modify roles in the system organization through this endpoint"
            )
        
        # Get user and verify they belong to this organization
        user = db_manager.get_creator_user_by_id(user_id)
        if not user:
            raise HTTPException(status_code=404, detail=f"User with id {user_id} not found")
        
        if user['organization_id'] != organization['id']:
            raise HTTPException(
                status_code=400, 
                detail=f"User {user_id} does not belong to organization '{slug}'"
            )
        
        # Assign the new role
        success = db_manager.assign_organization_role(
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
    try:
        await verify_admin_access(request)
        
        # Call database manager directly (same as core function)
        logger.info(f"Getting organization by slug: {slug}")
        org = db_manager.get_organization_by_slug(slug)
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
    try:
        await verify_admin_access(request)
        
        # Call database manager directly (similar to core function)
        logger.info(f"Updating organization: {slug}")

        # Get organization
        org = db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # Check if it's a system organization
        if org['is_system'] and update_data.status:
            raise HTTPException(status_code=400, detail="Cannot change status of system organization")

        # Update organization (only send non-None fields)
        update_dict = {k: v for k, v in update_data.dict().items() if v is not None}
        success = db_manager.update_organization(
            org_id=org['id'],
            name=update_dict.get('name'),
            status=update_dict.get('status'),
            config=update_dict.get('config')
        )

        if not success:
            raise HTTPException(status_code=500, detail="Failed to update organization")

        # Get updated organization
        updated_org = db_manager.get_organization_by_id(org['id'])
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
    try:
        await verify_admin_access(request)
        
        # Call database manager directly (same as core function)
        logger.info(f"Deleting organization: {slug}")

        # Get organization
        org = db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # Check if it's a system organization
        if org['is_system']:
            raise HTTPException(status_code=400, detail="Cannot delete system organization")

        # Delete organization
        success = db_manager.delete_organization(org['id'])
        if not success:
            raise HTTPException(status_code=500, detail="Failed to delete organization")

        return {"message": f"Organization '{slug}' deleted successfully"}
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting organization: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# Organization Migration Endpoints

class MigrationValidateRequest(BaseModel):
    target_organization_slug: str = Field(..., description="Target organization slug")

class MigrationRequest(BaseModel):
    target_organization_slug: str = Field(..., description="Target organization slug")
    conflict_strategy: Literal["rename", "skip", "fail"] = Field(default="rename", description="Conflict resolution strategy: 'rename', 'skip', or 'fail'")
    preserve_admin_roles: StrictBool = Field(default=False, description="Keep old organization admins as admins in target organization")
    delete_source: StrictBool = Field(default=False, description="Retire the source only if all records moved. Any retained records cancel the transfer.")

@router.post(
    "/organizations/{slug}/migration/validate",
    tags=["Organization Management"],
    summary="Validate Organization Migration",
    description="""Validate migration feasibility before execution. Checks for conflicts and returns resource counts.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/organizations/engineering/migration/validate' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "target_organization_slug": "main-org"
}'
```

Example Success Response:
```json
{
  "can_migrate": true,
  "conflicts": {
    "assistants": [
      {
        "id": 123,
        "name": "Math_Tutor",
        "owner": "teacher@school.edu",
        "conflict_reason": "Target org already has assistant with same name and owner"
      }
    ],
    "templates": []
  },
  "resources": {
    "users": 10,
    "assistants": 25,
    "templates": 5,
    "kbs": 8,
    "usage_logs": 1500
  },
  "source_org_slug": "engineering",
  "estimated_time_seconds": 45
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Migration validation completed"},
        400: {"model": ErrorResponse, "description": "Invalid request"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def validate_organization_migration(
    request: Request,
    slug: str,
    validation_data: MigrationValidateRequest
):
    """Validate organization migration feasibility"""
    try:
        await verify_admin_access(request)
        
        # Get source organization
        source_org = db_manager.get_organization_by_slug(slug)
        if not source_org:
            raise HTTPException(status_code=404, detail=f"Source organization '{slug}' not found")
        
        if source_org['is_system']:
            raise HTTPException(status_code=400, detail="Cannot migrate system organization")
        
        # Get target organization
        target_org = db_manager.get_organization_by_slug(validation_data.target_organization_slug)
        if not target_org:
            raise HTTPException(status_code=404, detail=f"Target organization '{validation_data.target_organization_slug}' not found")
        
        # Validate migration
        validation_result = db_manager.validate_migration(source_org['id'], target_org['id'])
        
        return validation_result
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error validating migration: {str(e)}")
        raise HTTPException(status_code=500, detail="Migration preview unavailable.") from e

@router.post(
    "/organizations/{slug}/migrate",
    tags=["Organization Management"],
    summary="Migrate Organization",
    description="""Migrate all resources from source organization to target organization.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/organizations/engineering/migrate' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "target_organization_slug": "main-org",
  "conflict_strategy": "rename",
  "preserve_admin_roles": false,
  "delete_source": false
}'
```

Example Success Response:
```json
{
  "success": true,
  "resources_migrated": {
    "users": 10,
    "roles": 10,
    "assistants": 25,
    "templates": 5,
    "kbs": 8,
    "usage_logs": 1500
  },
  "conflicts_resolved": {
    "assistants_renamed": 2,
    "templates_renamed": 0
  },
  "warnings": [
    "2 assistants were renamed due to conflicts"
  ]
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Migration completed successfully"},
        400: {"model": ErrorResponse, "description": "Invalid request or validation failed"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def migrate_organization(
    request: Request,
    slug: str,
    migration_data: MigrationRequest
):
    """Migrate organization to target organization"""
    try:
        await verify_admin_access(request)
        
        # Get source organization
        source_org = db_manager.get_organization_by_slug(slug)
        if not source_org:
            raise HTTPException(status_code=404, detail=f"Source organization '{slug}' not found")
        
        if source_org['is_system']:
            raise HTTPException(status_code=400, detail="Cannot migrate system organization")
        
        # Get target organization
        target_org = db_manager.get_organization_by_slug(migration_data.target_organization_slug)
        if not target_org:
            raise HTTPException(status_code=404, detail=f"Target organization '{migration_data.target_organization_slug}' not found")
        
        # Validate before migration
        validation_result = db_manager.validate_migration(source_org['id'], target_org['id'])
        if not validation_result.get('can_migrate'):
            raise HTTPException(
                status_code=409 if validation_result.get("blocking_resources") else 400,
                detail=validation_result.get('error', 'Migration validation failed')
            )
        
        return db_manager.migrate_organization_comprehensive(
            source_org_id=source_org['id'],
            target_org_id=target_org['id'],
            source_org_slug=source_org['slug'],
            conflict_strategy=migration_data.conflict_strategy,
            preserve_admin_roles=migration_data.preserve_admin_roles,
            delete_source=migration_data.delete_source,
        )

    except HTTPException:
        raise
    except MigrationConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:
        logger.exception("Organization migration failed")
        raise HTTPException(status_code=500, detail="Migration failed. No changes were saved.") from e

# Configuration management endpoints

@router.get(
    "/organizations/{slug}/config",
    tags=["Organization Management"],
    summary="Get Organization Configuration",
    description="""Get the full configuration of an organization.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/organizations/engineering/config' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "version": "1.0",
  "setups": {
    "default": {
      "name": "Production Setup",
      "providers": {
        "openai": {
          "api_key": "encrypted:...",
          "models": ["gpt-4o-mini"]
        }
      }
    }
  },
  "features": {
    "rag_enabled": true,
    "mcp_enabled": true
  },
  "limits": {
    "usage": {
      "tokens_per_month": 1000000
    }
  }
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Organization configuration retrieved"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def get_organization_config(
    request: Request,
    slug: str
):
    """Get organization configuration"""
    try:
        await verify_admin_access(request)
        
        # Call database manager directly (same as core function)
        logger.info(f"Getting organization config for: {slug}")
        org = db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # SECURITY: Sanitize config to remove API keys before sending to frontend
        return sanitize_org_config(org['config'])
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting organization config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@router.put(
    "/organizations/{slug}/config",
    tags=["Organization Management"],
    summary="Update Organization Configuration",
    description="""Update the full configuration of an organization.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/organizations/engineering/config' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "config": {
    "version": "1.0",
    "setups": {
      "default": {
        "name": "Updated Setup",
        "providers": {
          "openai": {
            "api_key": "sk-new-key",
            "models": ["gpt-4o-mini", "gpt-4o"]
          }
        }
      }
    }
  }
}'
```

Example Success Response:
```json
{
  "message": "Configuration updated successfully",
  "config": {...}
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Configuration updated successfully"},
        400: {"model": ErrorResponse, "description": "Invalid configuration"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def update_organization_config(
    request: Request,
    slug: str,
    config_data: Dict[str, Any]
):
    """Update organization configuration"""
    try:
        await verify_admin_access(request)
        
        # Call database manager directly (same as core function)
        logger.info(f"Updating organization config for: {slug}")

        # Get organization
        org = db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # Update config
        success = db_manager.update_organization_config(org['id'], config_data)
        if not success:
            raise HTTPException(status_code=500, detail="Failed to update configuration")

        # SECURITY: Do not echo back the full config with API keys
        # Return sanitized version instead
        return {"message": "Configuration updated successfully", "config": sanitize_org_config(config_data)}
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating organization config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# Usage and export endpoints

@router.get(
    "/organizations/{slug}/usage",
    tags=["Organization Management"],
    summary="Get Organization Usage",
    description="""Get current usage statistics for an organization.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/organizations/engineering/usage' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "limits": {
    "tokens_per_month": 1000000,
    "max_assistants": 100,
    "storage_gb": 10
  },
  "current": {
    "tokens_this_month": 150000,
    "storage_used_gb": 2.5,
    "last_reset": "2024-01-01T00:00:00Z"
  },
  "organization": {
    "id": 2,
    "slug": "engineering",
    "name": "Engineering Department"
  }
}
```
    """,
    response_model=OrganizationUsage,
    dependencies=[Depends(security)],
    responses={
        200: {"model": OrganizationUsage, "description": "Usage statistics retrieved"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def get_organization_usage(
    request: Request,
    slug: str
):
    """Get organization usage statistics"""
    try:
        await verify_admin_access(request)
        
        # Call database manager directly (same as core function)
        logger.info(f"Getting organization usage for: {slug}")

        # Get organization
        org = db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # Get usage from config
        usage_limits = org['config'].get('limits', {}).get('usage', {})
        current_usage = org['config'].get('limits', {}).get('current_usage', {})

        return {
            "limits": usage_limits,
            "current": current_usage,
            "organization": {
                "id": org['id'],
                "slug": org['slug'],
                "name": org['name']
            }
        }
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting organization usage: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get(
    "/organizations/{slug}/export",
    tags=["Organization Management"],
    summary="Export Organization Configuration",
    description="""Export portable organization settings and resource counts as JSON.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/organizations/engineering/export' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "export_version": "1.0",
  "export_date": "2024-01-15T10:00:00Z",
  "organization": {
    "slug": "engineering",
    "name": "Engineering Department",
    "config": {...}
  },
  "statistics": {
    "users_count": 25,
    "assistants_count": 150,
    "collections_count": 30
  }
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Organization configuration exported"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def export_organization(
    request: Request,
    slug: str
):
    """Export organization configuration"""
    try:
        await verify_admin_access(request)
        
        # Call database manager directly (same as core function)
        logger.info(f"Exporting organization: {slug}")

        org = db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        export_data = {
            "export_version": "1.0",
            "export_date": datetime.now().isoformat(),
            "organization": {
                "slug": org['slug'],
                "name": org['name'],
                "config": export_org_config(org['config'])
            },
            "statistics": db_manager.count_organization_resources(org['id'])
        }

        return export_data
            
    except HTTPException:
        raise
    except Exception:
        logger.exception("Error exporting organization")
        raise HTTPException(status_code=500, detail="Failed to export organization") from None

@router.post(
    "/organizations/system/sync",
    tags=["Organization Management"],
    summary="Sync System Organization",
    description="""Sync the system organization ('lamb') with environment variables.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/organizations/system/sync' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "message": "System organization synced successfully",
  "organization": {
    "id": 1,
    "slug": "lamb",
    "name": "LAMB System Organization",
    "config": {...}
  }
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "System organization synced successfully"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "System organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def sync_system_organization(
    request: Request
):
    """Sync system organization with environment variables"""
    try:
        await verify_admin_access(request)
        
        # Call database manager directly (same as core function)
        logger.info("Syncing system organization with environment variables")

        # Get system organization
        system_org = db_manager.get_organization_by_slug("lamb")
        if not system_org:
            raise HTTPException(status_code=404, detail="System organization not found")

        # Sync with environment
        db_manager.sync_system_org_with_env(system_org['id'])

        # Get updated organization
        updated_org = db_manager.get_organization_by_id(system_org['id'])

        return {
            "message": "System organization synced successfully",
            "organization": sanitize_organization(updated_org)
        }
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error syncing system organization: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# ============================================================================
# ORGANIZATION ADMIN ENDPOINTS
# These endpoints are for organization admins to manage their own organizations
# ============================================================================

# Pydantic models for organization admin endpoints
class OrgAdminUserCreate(BaseModel):
    email: str = Field(..., description="User email address")
    name: str = Field(..., description="User display name")
    password: str = Field(..., description="User password")
    enabled: bool = Field(True, description="Whether user is enabled")
    user_type: str = Field('creator', description="User type: 'creator' or 'end_user'")

class OrgAdminUserUpdate(BaseModel):
    name: Optional[str] = Field(None, description="User display name")
    enabled: Optional[bool] = Field(None, description="Whether user is enabled")

class OrgAdminPasswordChange(BaseModel):
    new_password: str = Field(..., description="New password for the user")

class OrgAdminSignupSettings(BaseModel):
    signup_enabled: bool = Field(..., description="Whether organization signup is enabled")
    signup_key: Optional[str] = Field(None, description="Organization signup key (required if signup_enabled is True)")

class OrgAdminApiSettings(BaseModel):
    model_config = {"protected_namespaces": ()}

    openai_api_key: Optional[str] = Field(None, description="OpenAI API key")
    openai_base_url: Optional[str] = Field(None, description="OpenAI API base URL (from OPENAI_BASE_URL env var)")
    ollama_base_url: Optional[str] = Field(None, description="Ollama server base URL (from OLLAMA_BASE_URL env var)")
    ollama_context_windows: Optional[ollama_context.Windows] = Field(
        None, description="Ollama context tokens by exact model ID. Omit to keep existing values or send {} to reset.")
    available_models: Optional[List[str]] = Field(None, description="List of available models (deprecated)")
    model_limits: Optional[Dict[str, Any]] = Field(None, description="Model usage limits")
    selected_models: Optional[Dict[str, List[str]]] = Field(None, description="Selected models per provider")
    default_models: Optional[Dict[str, str]] = Field(None, description="Default model per provider")
    global_default_model: Optional[Dict[str, str]] = Field(None, description="Global default model for the organization")
    small_fast_model: Optional[Dict[str, str]] = Field(None, description="Small fast model for auxiliary operations")

class OrgAdminKBSettings(BaseModel):
    url: str = Field(..., description="Knowledge Base server URL")
    api_key: Optional[str] = Field(None, description="Knowledge Base server API key (leave empty to keep existing)")
    embedding_model: Optional[str] = Field(None, description="Default embedding model")
    collection_defaults: Optional[Dict[str, Any]] = Field(None, description="Default settings for new collections")

class KBTestRequest(BaseModel):
    url: str = Field(..., description="KB server URL to test")
    api_key: str = Field(..., description="API key to test")

class OrgUserResponse(BaseModel):
    image_access: Optional[bool] = None
    image_default: bool = False
    id: int
    email: str
    name: str
    enabled: bool
    created_at: int
    role: str = "member"
    user_type: str = "creator"
    auth_provider: str = "password"
    lti_user_id: Optional[str] = None
    user_config: Optional[Dict[str, Any]] = None

# Organization Admin Dashboard endpoint
@router.get(
    "/org-admin/dashboard",
    tags=["Organization Admin"],
    summary="Get Organization Dashboard Info",
    description="""Get dashboard information for organization admin including organization details, user count, and settings summary.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/dashboard' \\
-H 'Authorization: Bearer <org_admin_token>'
```

Example Success Response:
```json
{
  "organization": {
    "id": 2,
    "name": "Engineering Department", 
    "slug": "engineering",
    "status": "active"
  },
  "stats": {
    "total_users": 15,
    "active_users": 12,
    "disabled_users": 3
  },
  "settings": {
    "signup_enabled": true,
    "api_configured": true,
    "total_assistants": 8
  }
}
```
    """,
    dependencies=[Depends(security)]
)
async def get_organization_dashboard(request: Request, org: Optional[str] = None):
    """Get organization admin dashboard information"""
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        organization = admin_info['organization']
        
        # Get organization statistics
        org_users = db_manager.get_organization_users(org_id)
        
        active_users = len([u for u in org_users if u.get('enabled', True)])
        disabled_users = len(org_users) - active_users
        
        # Get organization configuration
        config = organization.get('config', {})
        features = config.get('features', {})
        
        # Check API status
        from .api_status_checker import check_organization_api_status
        try:
            api_status = await check_organization_api_status(config)
        except Exception as e:
            logger.error(f"Error checking API status: {e}")
            api_status = {
                "overall_status": "error",
                "providers": {},
                "summary": {"configured_count": 0, "working_count": 0, "total_models": 0}
            }

        # Get enabled models for each provider
        setups = config.get('setups', {})
        default_setup = setups.get('default', {})
        providers = default_setup.get('providers', {})

        for provider_name in api_status.get("providers", {}):
            if provider_name in providers:
                provider_config = providers[provider_name]
                enabled_models = provider_config.get('models', [])
                api_status["providers"][provider_name]["enabled_models"] = enabled_models
                api_status["providers"][provider_name]["default_model"] = provider_config.get('default_model', '')
        
        # Check LTI creator key status
        lti_creator_key = db_manager.get_lti_creator_key(org_id)
        lti_creator_enabled = bool(lti_creator_key and lti_creator_key.get('enabled', False))

        # Get assistant count
        org_assistants = db_manager.get_assistants_by_organization(org_id)
        total_assistants = len(org_assistants)
        published_assistants = len([a for a in org_assistants if a.get('published')])

        # Get default models from config
        global_default_model = default_setup.get('global_default_model', {})
        small_fast_model = default_setup.get('small_fast_model', {})

        # Get LTI activities count
        lti_activities = db_manager.get_lti_activities_by_org(org_id)
        total_lti_activities = len(lti_activities)

        dashboard_info = {
            "organization": {
                "id": organization['id'],
                "name": organization['name'],
                "slug": organization['slug'],
                "status": organization['status']
            },
            "stats": {
                "total_users": len(org_users),
                "active_users": active_users,
                "disabled_users": disabled_users,
                "total_assistants": total_assistants,
                "published_assistants": published_assistants,
                "total_lti_activities": total_lti_activities
            },
            "settings": {
                "signup_enabled": features.get('signup_enabled', False),
                "api_configured": api_status["overall_status"] in ["working", "partial"],
                "signup_key_set": bool(features.get('signup_key')),
                "lti_creator_enabled": lti_creator_enabled
            },
            "default_models": {
                "global_default": {
                    "provider": global_default_model.get('provider', ''),
                    "model": global_default_model.get('model', '')
                },
                "small_fast": {
                    "provider": small_fast_model.get('provider', ''),
                    "model": small_fast_model.get('model', '')
                }
            },
            "api_status": api_status
        }
        
        return dashboard_info
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting organization dashboard: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# Organization User Management endpoints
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
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        
        users = db_manager.get_organization_users(org_id)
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
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        
        # Create user with organization assignment
        user_id = db_manager.create_creator_user(
            user_email=user_data.email,
            user_name=user_data.name,
            password=user_data.password,
            organization_id=org_id,
            user_type=user_data.user_type
        )
        
        if not user_id:
            raise HTTPException(status_code=400, detail="Failed to create user")
        
        # Assign member role
        if not db_manager.assign_organization_role(org_id, user_id, "member"):
            logger.warning(f"Failed to assign member role to user {user_id}")
        
        # Set enabled status if needed
        if not user_data.enabled and not db_manager.disable_user(user_id):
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
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        
        # Verify user belongs to this organization
        user = db_manager.get_creator_user_by_id(user_id)
        if not user or user.get('organization_id') != org_id:
            raise HTTPException(status_code=404, detail="User not found in this organization")
        refuse_system_administrator_target(admin_info, user)
        
        # Update the user’s display name in LAMB.
        if user_data.name is not None:
            name = user_data.name.strip()
            if not name or len(name) > 255:
                raise HTTPException(status_code=422, detail="The name must have between 1 and 255 characters")
            if not db_manager.update_creator_user_name(user_id, name):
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
            
            change_status = db_manager.enable_user if user_data.enabled else db_manager.disable_user
            if db_manager.is_user_enabled(user_id) != user_data.enabled and not change_status(user_id):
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
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        
        # Verify user belongs to this organization
        user = db_manager.get_creator_user_by_id(user_id)
        if not user or user.get('organization_id') != org_id:
            raise HTTPException(status_code=404, detail="User not found in this organization")
        refuse_system_administrator_target(admin_info, user)
        
        # Change password using UserCreatorManager (same as system admin)
        from .user_creator import UserCreatorManager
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
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        
        # Verify user belongs to this organization
        user = db_manager.get_creator_user_by_id(user_id)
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
        user_role = db_manager.get_user_organization_role(user_id, org_id)
        if user_role in ['owner', 'admin']:
            raise HTTPException(
                status_code=403,
                detail="Cannot delete an organization admin or owner. Please remove their admin privileges first."
            )
        
        
        # Delete user from LAMB database
        if not db_manager.delete_creator_user(user_id):
            logger.error(f"Failed to delete user {user_email} from LAMB database")
            raise HTTPException(status_code=500, detail="Failed to delete user from LAMB database")
        
        logger.info(f"Organization admin {current_user_email} deleted user {user_email} (ID: {user_id}) from organization {org_id}")
        return {"message": f"User {user_email} has been permanently deleted"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting organization user: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Bulk User Management Endpoints
# ============================================================================

@router.post(
    "/org-admin/users/enable-bulk",
    tags=["Organization Admin - Bulk Operations"],
    summary="Bulk Enable Users",
    description="""Enable multiple user accounts at once. Only affects users 
    in the admin's organization.
    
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
    from .bulk_operations import log_bulk_operation
    
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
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
            user = db_manager.get_creator_user_by_id(user_id)
            if user and user['organization_id'] == org_id and not is_protected_from(admin_info, user):
                valid_user_ids.append(user_id)
        
        if not valid_user_ids:
            raise HTTPException(
                status_code=400,
                detail="No valid users found in your organization"
            )
        
        # Execute bulk enable
        result = db_manager.enable_users_bulk(valid_user_ids)
        
        # Log the operation
        log_bulk_operation(
            db_manager=db_manager,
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
    description="""Disable multiple user accounts at once. Only affects users 
    in the admin's organization. Admin cannot disable themselves.
    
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
    from .bulk_operations import log_bulk_operation
    
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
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
            user = db_manager.get_creator_user_by_id(user_id)
            if user and user['organization_id'] == org_id and not is_protected_from(admin_info, user):
                valid_user_ids.append(user_id)
        
        if not valid_user_ids:
            raise HTTPException(
                status_code=400,
                detail="No valid users found in your organization"
            )
        
        # Execute bulk disable
        result = db_manager.disable_users_bulk(valid_user_ids)
        
        # Log the operation
        log_bulk_operation(
            db_manager=db_manager,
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


# ============================================================================
# Organization Settings Management
# ============================================================================
@router.get(
    "/org-admin/settings/signup", 
    tags=["Organization Admin - Settings"],
    summary="Get Signup Settings",
    description="Get current signup settings for the organization",
    dependencies=[Depends(security)]
)
async def get_signup_settings(request: Request, org: Optional[str] = None):
    """Get organization signup settings"""
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']
        
        config = organization.get('config', {})
        features = config.get('features', {})
        
        return {
            "signup_enabled": features.get('signup_enabled', False),
            "signup_key": features.get('signup_key', ''),
            "signup_key_masked": bool(features.get('signup_key'))
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting signup settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@router.put(
    "/org-admin/settings/signup",
    tags=["Organization Admin - Settings"],
    summary="Update Signup Settings", 
    description="""Update signup settings for the organization.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/signup' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "signup_enabled": true,
  "signup_key": "my-org-signup-key-2024"
}'
```
    """,
    dependencies=[Depends(security)]
)
async def update_signup_settings(request: Request, settings: OrgAdminSignupSettings, org: Optional[str] = None):
    """Update organization signup settings"""
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        organization = admin_info['organization']
        
        # Validate signup key if signup is enabled
        if settings.signup_enabled:
            if not settings.signup_key or len(settings.signup_key.strip()) == 0:
                raise HTTPException(status_code=400, detail="Signup key is required when signup is enabled")
            
            # Validate signup key format
            is_valid, error_msg = db_manager.validate_signup_key_format(settings.signup_key)
            if not is_valid:
                raise HTTPException(status_code=400, detail=f"Invalid signup key: {error_msg}")
            
            # Check uniqueness (excluding current organization)
            if not db_manager.validate_signup_key_uniqueness(settings.signup_key, exclude_org_id=org_id):
                raise HTTPException(status_code=400, detail="Signup key already exists in another organization")
        
        # Update organization configuration
        config = organization.get('config', {})
        if 'features' not in config:
            config['features'] = {}
        
        config['features']['signup_enabled'] = settings.signup_enabled
        if settings.signup_enabled and settings.signup_key:
            config['features']['signup_key'] = settings.signup_key.strip()
        elif 'signup_key' in config['features']:
            del config['features']['signup_key']
        
        # Save configuration
        if not db_manager.update_organization_config(org_id, config):
            raise HTTPException(status_code=500, detail="Failed to update signup settings")
        
        return {"message": "Signup settings updated successfully"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating signup settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

class OrgAdminApiAccessSettings(BaseModel):
    api_access: bool = Field(..., description="Allow creators of this organization to create personal API keys (#519)")


@router.get(
    "/org-admin/settings/api-access",
    tags=["Organization Admin - Settings"],
    summary="Get Creator API Access",
    description="Whether creators of the organization may create personal API keys for the OpenAI-compatible API.",
    dependencies=[Depends(security)]
)
async def get_api_access_settings(request: Request, org: Optional[str] = None):
    target_org_id = None
    if org:
        target_organization = db_manager.get_organization_by_slug(org)
        if not target_organization:
            raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
        target_org_id = target_organization['id']
    admin_info = await verify_organization_admin_access(request, target_org_id)
    features = admin_info['organization'].get('config', {}).get('features', {})
    return {"api_access": bool(features.get('api_access', False))}


@router.put(
    "/org-admin/settings/api-access",
    tags=["Organization Admin - Settings"],
    summary="Update Creator API Access",
    description="""Enable or disable personal API keys for the organization's creators. Disabling stops every existing key of the organization at once; keys are not deleted.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/api-access' \\
-H 'Authorization: Bearer <org_admin_token>' -H 'Content-Type: application/json' \\
-d '{"api_access": true}'
```
""",
    dependencies=[Depends(security)]
)
async def update_api_access_settings(request: Request, settings: OrgAdminApiAccessSettings, org: Optional[str] = None):
    target_org_id = None
    if org:
        target_organization = db_manager.get_organization_by_slug(org)
        if not target_organization:
            raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
        target_org_id = target_organization['id']
    admin_info = await verify_organization_admin_access(request, target_org_id)
    config = admin_info['organization'].get('config', {})
    config.setdefault('features', {})['api_access'] = settings.api_access
    if not db_manager.update_organization_config(admin_info['organization_id'], config):
        raise HTTPException(status_code=500, detail="Failed to update API access")
    return {"api_access": settings.api_access}


@router.get("/org-admin/service-log", dependencies=[Depends(security)])
async def organization_service_log(request: Request, org: Optional[str] = None,
                                   limit: int = Query(20, ge=1, le=100),
                                   offset: int = Query(0, ge=0, le=2**31 - 1)):
    """Aggregated service failures for a verified organization administrator."""
    from lamb.service_log import page
    admin = await _settings_admin(request, org)
    if not admin.get("organization_id"):
        raise HTTPException(403, "An organization is required")
    return page(db_manager, admin["organization_id"], limit=limit, offset=offset)


@router.get("/service-log", dependencies=[Depends(security)])
async def site_service_log(auth: AuthContext = Depends(get_auth_context),
                           limit: int = Query(20, ge=1, le=100),
                           offset: int = Query(0, ge=0, le=2**31 - 1)):
    """Cross-organization counters for site administrators only."""
    from lamb.service_log import page
    if not auth.is_system_admin:
        raise HTTPException(403, "Site administrator required")
    return page(db_manager, None, limit=limit, offset=offset)


class AdminKeyBody(BaseModel):
    label: Optional[str] = Field(None, max_length=100)
    assistant_ids: List[int] = Field(..., min_length=1, max_length=200)
    expires_in_days: int = Field(..., ge=1, le=365, description="An administrator's key always expires")


def _admin_key_view(key: Dict[str, Any]) -> Dict[str, Any]:
    return {k: key.get(k) for k in ("id", "origin", "key_prefix", "label", "status", "created_at", "created_by",
                                    "expires_at", "last_used_at", "revoked_at", "assistant_ids")}


@router.get("/org-admin/keys", tags=["Organization Admin - Settings"],
            summary="Keys administrators issued for applications", dependencies=[Depends(security)])
async def list_admin_keys(request: Request, org: Optional[str] = None):
    """The organization's administrator keys and the published assistants a new one may name
    (access design of 13 December 2026, decision 3). Never the secret."""
    from lamb import access_keys
    admin_info = await _settings_admin(request, org)
    org_id = admin_info['organization_id']
    return {"assistants": access_keys.organization_published(db_manager, org_id),
            "keys": [_admin_key_view(k) for k in access_keys.organization_keys(db_manager, org_id)]}


@router.post("/org-admin/keys", status_code=201, tags=["Organization Admin - Settings"],
             summary="Issue a key for an application", dependencies=[Depends(security)])
async def issue_admin_key(request: Request, body: AdminKeyBody, org: Optional[str] = None):
    """A key that names some of the organization's published assistants and expires. The secret
    is shown once. A system administrator's key stops when that account stops being one; an
    organization administrator's, when the account loses that role."""
    import time
    from lamb import access_keys
    admin_info = await _settings_admin(request, org)
    caller = _build_auth_context(request.headers.get("Authorization", "").replace("Bearer ", "", 1))
    if caller is not None and (caller.token_payload or {}).get("takeover"):
        raise HTTPException(status_code=403, detail="Keys cannot be issued while acting as another user")
    org_id = admin_info['organization_id']
    published = {a["id"] for a in access_keys.organization_published(db_manager, org_id)}
    named = set(body.assistant_ids)
    if named - published:
        raise HTTPException(status_code=400, detail=f"Not published in this organization: {sorted(named - published)}")
    origin = "system_admin" if admin_info.get('role') == 'system_admin' else "org_admin"
    expires_at = int(time.time()) + body.expires_in_days * 86400
    created, secret = access_keys.issue(db_manager, origin=origin, organization_id=org_id,
                                        owner_user_id=admin_info['user_id'], assistant_ids=named, label=body.label,
                                        expires_at=expires_at, created_by=admin_info['user_id'])
    logger.info(f"{origin} key {created['id']} issued for organization {org_id}, {len(named)} assistants")
    return {**_admin_key_view(created), "api_key": secret}


@router.delete("/org-admin/keys/{key_id}", status_code=204, tags=["Organization Admin - Settings"],
               summary="Revoke an administrator's key", dependencies=[Depends(security)])
async def revoke_admin_key(request: Request, key_id: int, org: Optional[str] = None):
    from lamb import access_keys
    admin_info = await _settings_admin(request, org)
    key = access_keys.describe(db_manager, key_id)
    if not key or key["organization_id"] != admin_info['organization_id'] or key["origin"] not in ("org_admin", "system_admin"):
        raise HTTPException(status_code=404, detail="Key not found")
    if not access_keys.revoke(db_manager, key_id, by=admin_info['user_id']):
        raise HTTPException(status_code=404, detail="Key not found or already revoked")
    from fastapi import Response
    return Response(status_code=204)


class OrgMediaSettings(BaseModel):
    creator_uploads_enabled: Optional[bool] = Field(None, description="Allow temporary file input in Creator chat")
    extra_sites: List[str] = Field(default_factory=list, description="Sites this organization adds to the site's list")
    uploads_enabled: bool = Field(False, description="Students may attach a file or a picture in the chat")
    upload_limit_bytes: Optional[int] = Field(None, ge=1, le=50 * 1024 * 1024,
                                              description="Largest upload; empty for the site's limit (2 MB unless changed)")


class SiteMediaSettings(BaseModel):
    max_upload_bytes: Optional[int] = Field(None, ge=1, le=50 * 1024 * 1024, strict=True,
                                            description="Site-wide ceiling, including organization overrides")
    sites: List[str] = Field(..., description="Sites every organization's student chat may show pictures and video from")
    upload_limit_bytes: int = Field(2 * 1024 * 1024, ge=1, le=50 * 1024 * 1024)


async def _settings_admin(request: Request, org: Optional[str]):
    target_org_id = None
    if org:
        target_organization = db_manager.get_organization_by_slug(org)
        if not target_organization:
            raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
        target_org_id = target_organization['id']
    return await verify_organization_admin_access(request, target_org_id)


@router.get("/org-admin/settings/images", tags=["Organization Admin - Settings"], dependencies=[Depends(security)])
async def get_image_settings(request: Request, org: Optional[str] = None):
    info = await _settings_admin(request, org)
    return image_settings.status(info["organization"].get("config") or {})


@router.put("/org-admin/settings/images", tags=["Organization Admin - Settings"], dependencies=[Depends(security)])
async def set_image_settings(request: Request, body: image_settings.ImageSettings, org: Optional[str] = None):
    info = await _settings_admin(request, org)
    return image_settings.update(db_manager, info["organization_id"], body)


@router.put("/org-admin/users/{user_id}/image-access", tags=["Organization Admin - User Management"],
            dependencies=[Depends(security)])
async def set_creator_image_access(request: Request, user_id: int, body: image_settings.ImageAccess,
                                   org: Optional[str] = None):
    info = await _settings_admin(request, org)
    image_access.set_access(db_manager, info["organization_id"], user_id, body.enabled,
                            info.get("role") == "system_admin")
    return {"image_access": body.enabled}


def _media_view(organization_id: int) -> Dict[str, Any]:
    from lamb import media_policy
    config = media_policy.media_settings(db_manager.get_organization_by_id(organization_id))
    own_limit = config.get('upload_limit_bytes')
    policy = media_policy.upload_policy(db_manager, organization_id)
    return {"site_sites": media_policy.site_sites(db_manager),
            "creator_uploads_enabled": (config.get("features") or {}).get("creator_uploads") is True,
            "max_upload_bytes": site_ceiling(db_manager),
            "extra_sites": media_policy.organization_sites(db_manager, organization_id),
            "allowed_sites": media_policy.allowed_sites(db_manager, organization_id),
            "uploads_enabled": policy["enabled"],
            "upload_limit_bytes": own_limit if isinstance(own_limit, int) else None,
            "effective_upload_limit_bytes": policy["limit_bytes"],
            "site_upload_limit_bytes": media_policy.site_upload_limit(db_manager)}


@router.get("/org-admin/settings/library-plugins", tags=["Organization Admin - Settings"],
            summary="Effective Library import plugins", dependencies=[Depends(security)])
async def get_library_plugins(request: Request, org: Optional[str] = None):
    """Resolve permissions for the same selected organization as other admin settings."""
    from creator_interface.library_manager_client import LibraryManagerClient

    admin = await _settings_admin(request, org)
    return await LibraryManagerClient().get_admin_plugins(admin["organization"])


@router.get("/org-admin/settings/media", tags=["Organization Admin - Settings"],
            summary="Outside sites and uploads in the student chat", dependencies=[Depends(security)])
async def get_media_settings(request: Request, org: Optional[str] = None):
    """The site's list of outside sites, what this organization adds, and whether students may upload
    (access design of 13 December 2026, decisions 19, 20, 26, 33, 34)."""
    admin_info = await _settings_admin(request, org)
    return _media_view(admin_info['organization_id'])


@router.put("/org-admin/settings/media", tags=["Organization Admin - Settings"],
            summary="Update this organization's outside sites and uploads", dependencies=[Depends(security)])
async def update_media_settings(request: Request, settings: OrgMediaSettings, org: Optional[str] = None):
    from lamb import media_policy
    admin_info = await _settings_admin(request, org)
    try:
        extra = media_policy.normalize_list(settings.extra_sites)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    config = media_policy.media_settings(db_manager.get_organization_by_id(admin_info['organization_id']))
    config['media_sites_extra'] = extra
    config.setdefault('features', {})['student_uploads'] = settings.uploads_enabled
    if settings.creator_uploads_enabled is not None:
        config['features']['creator_uploads'] = settings.creator_uploads_enabled
    if settings.upload_limit_bytes is None:
        config.pop('upload_limit_bytes', None)
    else:
        config['upload_limit_bytes'] = settings.upload_limit_bytes
    if not db_manager.update_organization_config(admin_info['organization_id'], config):
        raise HTTPException(status_code=500, detail="Failed to update the media settings")
    return _media_view(admin_info['organization_id'])


@router.put("/org-admin/settings/media/site", tags=["Organization Admin - Settings"],
            summary="Update the site's outside sites and upload limit (system administrator)", dependencies=[Depends(security)])
async def update_site_media_settings(request: Request, settings: SiteMediaSettings):
    from lamb import media_policy
    admin_info = await _settings_admin(request, None)
    if admin_info.get('role') != 'system_admin':
        raise HTTPException(status_code=403, detail="Only a system administrator sets the site's list")
    try:
        sites = media_policy.normalize_list(settings.sites)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    system = db_manager.get_organization_by_slug("lamb")
    config = media_policy.media_settings(system)
    if settings.max_upload_bytes is not None:
        config['max_upload_bytes'] = settings.max_upload_bytes
    config['media_sites'] = sites
    config['site_upload_limit_bytes'] = settings.upload_limit_bytes
    if not db_manager.update_organization_config(system['id'], config):
        raise HTTPException(status_code=500, detail="Failed to update the site's media settings")
    return {"sites": media_policy.site_sites(db_manager), "upload_limit_bytes": media_policy.site_upload_limit(db_manager)}


@router.get(
    "/org-admin/settings/api",
    tags=["Organization Admin - Settings"], 
    summary="Get API Settings",
    description="Get current API configuration for the organization",
    dependencies=[Depends(security)]
)
async def get_api_settings(request: Request, org: Optional[str] = None):
    """Get organization API settings"""
    import config as app_config
    from lamb.completions.provider_config import effective_openai_config
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']
        
        config = organization.get('config', {})
        setups = config.get('setups', {})
        default_setup = setups.get('default', {})
        providers = default_setup.get('providers', {})
        
        # Get API status to show available models
        from .api_status_checker import check_organization_api_status
        try:
            api_status = await check_organization_api_status(config)
        except Exception as e:
            logger.error(f"Error checking API status for settings: {e}")
            api_status = {"providers": {}}
        
        # Get currently selected models and default models for each provider
        selected_models = {}
        default_models = {}
        available_models = {}

        for provider_name, provider_status in api_status.get("providers", {}).items():
            if provider_status.get("status") == "working":
                available_models[provider_name] = provider_status.get("models", [])

                # Get selected models from provider config
                provider_config = providers.get(provider_name, {})
                selected_models[provider_name] = provider_config.get("models", [])

                # If no models are explicitly selected, default to all available
                if not selected_models[provider_name] and available_models[provider_name]:
                    selected_models[provider_name] = available_models[provider_name].copy()

                # Get default model from provider config
                default_models[provider_name] = provider_config.get("default_model", "")

        # Get global model configurations
        global_default_model = default_setup.get('global_default_model', {})
        small_fast_model = default_setup.get('small_fast_model', {})

        return {
            "openai_api_key_set": bool(providers.get('openai', {}).get('api_key')),
            "openai_base_url": effective_openai_config(providers.get('openai'))['base_url'],
            "openai_default_base_url": effective_openai_config({})['base_url'],
            "openai_base_url_is_default": not bool((providers.get('openai', {}).get('base_url') or '').strip()),
            "ollama_base_url": providers.get('ollama', {}).get('base_url') or app_config.OLLAMA_BASE_URL,
            "ollama_context_default": ollama_context.DEFAULT_WINDOW,
            "ollama_context_windows": ollama_context.configured_windows(providers.get("ollama", {})),
            "available_models": available_models,
            "selected_models": selected_models,
            "default_models": default_models,
            "global_default_model": global_default_model,
            "small_fast_model": small_fast_model,
            "api_status": api_status
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting API settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@router.put(
    "/org-admin/settings/api",
    tags=["Organization Admin - Settings"],
    summary="Update API Settings",
    description="""Update API configuration for the organization.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/api' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "openai_api_key": "sk-...",
  "available_models": ["gpt-4", "gpt-3.5-turbo", "gpt-4-turbo"],
  "model_limits": {
    "gpt-4": {"daily_limit": 100, "per_user_limit": 10},
    "gpt-3.5-turbo": {"daily_limit": 1000, "per_user_limit": 50}
  }
}'
```
    """,
    dependencies=[Depends(security)]
)
async def update_api_settings(request: Request, settings: OrgAdminApiSettings, org: Optional[str] = None):
    """Update organization API settings"""
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        organization = admin_info['organization']
        
        # Update organization configuration
        config = organization.get('config', {})
        
        # Ensure setups structure exists
        if 'setups' not in config:
            config['setups'] = {}
        if 'default' not in config['setups']:
            config['setups']['default'] = {}
        if 'providers' not in config['setups']['default']:
            config['setups']['default']['providers'] = {}
        
        providers = config['setups']['default']['providers']
        
        # Update OpenAI configuration
        if settings.openai_api_key:
            if 'openai' not in providers:
                providers['openai'] = {}
            providers['openai']['api_key'] = settings.openai_api_key
        
        if 'openai_base_url' in settings.model_fields_set:
            if 'openai' not in providers:
                providers['openai'] = {}
            # Explicit blank restores the documented deployment default; omitted
            # fields preserve a custom endpoint during unrelated settings updates.
            providers['openai']['base_url'] = (settings.openai_base_url or '').strip().rstrip('/')
            logger.info("Updated organization OpenAI endpoint selection")
        
        # Update Ollama configuration
        if settings.ollama_base_url:
            if 'ollama' not in providers:
                providers['ollama'] = {}
            providers['ollama']['base_url'] = settings.ollama_base_url.rstrip('/')
            logger.info(f"Updated Ollama base URL to: {settings.ollama_base_url}")
        
        # Update selected models per provider
        if settings.selected_models is not None:
            for provider_name, model_list in settings.selected_models.items():
                if provider_name not in providers:
                    providers[provider_name] = {}
                providers[provider_name]['models'] = model_list
                logger.info(f"Updated {provider_name} enabled models: {len(model_list)} models selected")

        # Update default models per provider
        if settings.default_models is not None:
            for provider_name, default_model in settings.default_models.items():
                if provider_name not in providers:
                    providers[provider_name] = {}
                providers[provider_name]['default_model'] = default_model
                logger.info(f"Updated {provider_name} default model: {default_model}")

            # Auto-manage default models: ensure default model is in enabled models list
            for provider_name, default_model in settings.default_models.items():
                if default_model and provider_name in settings.selected_models:
                    enabled_models = settings.selected_models[provider_name]
                    if default_model not in enabled_models:
                        if enabled_models:
                            # Auto-select first enabled model as default
                            new_default = enabled_models[0]
                            providers[provider_name]['default_model'] = new_default
                            settings.default_models[provider_name] = new_default
                            logger.info(f"Auto-corrected {provider_name} default model from '{default_model}' to '{new_default}' (not in enabled models)")
                        else:
                            # No models enabled, clear default
                            providers[provider_name]['default_model'] = ""
                            settings.default_models[provider_name] = ""
                            logger.info(f"Cleared {provider_name} default model (no models enabled)")

            # Auto-update assistant_defaults if current default model is not in enabled list
            if 'assistant_defaults' not in config:
                config['assistant_defaults'] = {}

            assistant_defaults = config['assistant_defaults']
            current_connector = assistant_defaults.get('connector')
            current_llm = assistant_defaults.get('llm')

            # Check if current connector's default model is still valid
            if current_connector and current_connector in settings.selected_models:
                enabled_models_for_connector = settings.selected_models[current_connector]

                # If current llm is not in the newly enabled models list
                if current_llm and current_llm not in enabled_models_for_connector:
                    if enabled_models_for_connector:  # If there are models enabled
                        # Update to first enabled model
                        new_default_llm = enabled_models_for_connector[0]
                        assistant_defaults['llm'] = new_default_llm
                        config['assistant_defaults'] = assistant_defaults
                        logger.info(f"Auto-updated assistant_defaults.llm from '{current_llm}' to '{new_default_llm}' (not in enabled models for {current_connector})")
                    else:
                        # No models enabled for this connector - clear the default
                        logger.warning(f"No models enabled for connector '{current_connector}', clearing assistant_defaults.llm")
                        assistant_defaults['llm'] = ''
                        config['assistant_defaults'] = assistant_defaults
        
        # Legacy support: Update available models (deprecated)
        if settings.available_models is not None:
            if 'models' not in config:
                config['models'] = {}
            config['models']['available'] = settings.available_models
        
        # Update model limits
        if settings.model_limits is not None:
            if 'models' not in config:
                config['models'] = {}
            config['models']['limits'] = settings.model_limits

        # Update global-default-model configuration
        if settings.global_default_model is not None:
            provider = settings.global_default_model.get('provider', '')
            model = settings.global_default_model.get('model', '')
            
            # Validate that the provider exists and is enabled
            if provider and model:
                if provider not in providers:
                    logger.warning(f"Global-default-model provider '{provider}' not configured, ignoring")
                else:
                    # Validate that the model is in the enabled models list
                    enabled_models = providers.get(provider, {}).get('models', [])
                    if model not in enabled_models:
                        logger.warning(f"Global-default-model '{model}' not in enabled models for {provider}, auto-correcting")
                        if enabled_models:
                            # Auto-select first enabled model
                            model = enabled_models[0]
                            settings.global_default_model['model'] = model
                            logger.info(f"Auto-corrected global-default-model to '{model}'")
                        else:
                            # No models enabled, clear the configuration
                            settings.global_default_model = {"provider": "", "model": ""}
                            logger.warning(f"No models enabled for {provider}, clearing global-default-model")
                    
                    # Save to config
                    if 'default' not in config['setups']:
                        config['setups']['default'] = {}
                    
                    config['setups']['default']['global_default_model'] = {
                        "provider": settings.global_default_model.get('provider', ''),
                        "model": settings.global_default_model.get('model', '')
                    }
                    logger.info(f"Updated global-default-model: {settings.global_default_model}")
            else:
                # Clear global-default-model if empty
                if 'default' in config['setups']:
                    config['setups']['default']['global_default_model'] = {"provider": "", "model": ""}
                logger.info("Cleared global-default-model configuration")

        # Update small-fast-model configuration
        if settings.small_fast_model is not None:
            provider = settings.small_fast_model.get('provider', '')
            model = settings.small_fast_model.get('model', '')
            
            # Validate that the provider exists and is enabled
            if provider and model:
                if provider not in providers:
                    logger.warning(f"Small-fast-model provider '{provider}' not configured, ignoring")
                else:
                    # Validate that the model is in the enabled models list
                    enabled_models = providers.get(provider, {}).get('models', [])
                    if model not in enabled_models:
                        logger.warning(f"Small-fast-model '{model}' not in enabled models for {provider}, auto-correcting")
                        if enabled_models:
                            # Auto-select first enabled model
                            model = enabled_models[0]
                            settings.small_fast_model['model'] = model
                            logger.info(f"Auto-corrected small-fast-model to '{model}'")
                        else:
                            # No models enabled, clear the configuration
                            settings.small_fast_model = {"provider": "", "model": ""}
                            logger.warning(f"No models enabled for {provider}, clearing small-fast-model")
                    
                    # Save to config
                    if 'default' not in config['setups']:
                        config['setups']['default'] = {}
                    
                    config['setups']['default']['small_fast_model'] = {
                        "provider": settings.small_fast_model.get('provider', ''),
                        "model": settings.small_fast_model.get('model', '')
                    }
                    logger.info(f"Updated small-fast-model: {settings.small_fast_model}")
            else:
                # Clear small-fast-model if empty
                if 'default' in config['setups']:
                    config['setups']['default']['small_fast_model'] = {"provider": "", "model": ""}
                logger.info("Cleared small-fast-model configuration")

        if settings.ollama_context_windows is not None:
            if "ollama" in providers:
                providers["ollama"]["context_windows"] = settings.ollama_context_windows
            elif settings.ollama_context_windows:
                raise HTTPException(400, "Configure the Ollama provider before selecting context windows.")

        # Save configuration
        if not db_manager.update_organization_config(org_id, config):
            raise HTTPException(status_code=500, detail="Failed to update API settings")

        return {"message": "API settings updated successfully"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating API settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# KNOWLEDGE BASE SERVER SETTINGS MANAGEMENT
# ============================================================================

@router.get(
    "/org-admin/settings/kb",
    tags=["Organization Admin - Settings"],
    summary="Get KB Server Settings",
    description="""Get Knowledge Base server configuration for the organization.
    
Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/settings/kb' \\
-H 'Authorization: Bearer <org_admin_token>'
```

Example Success Response:
```json
{
  "url": "http://kb:9090",
  "api_key_set": true,
  "embedding_model": "all-MiniLM-L6-v2",
  "collection_defaults": {
    "chunk_size": 1000,
    "chunk_overlap": 200
  }
}
```
    """,
    dependencies=[Depends(security)]
)
async def get_kb_settings(request: Request, org: Optional[str] = None):
    """Get organization KB server settings"""
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']
        
        config = organization.get('config', {})
        kb_server = config.get('kb_server', {})
        
        return {
            "url": kb_server.get('url', ''),
            "api_key_set": bool(kb_server.get('api_key')),
            "embedding_model": kb_server.get('embedding_model', ''),
            "collection_defaults": kb_server.get('collection_defaults', {})
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting KB settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/org-admin/settings/kb/test",
    tags=["Organization Admin - Settings"],
    summary="Test KB Server Connection",
    description="""Test connection to Knowledge Base server before saving configuration.
    
Tests both the health endpoint and API authentication.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/org-admin/settings/kb/test' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "url": "http://kb:9090",
  "api_key": "your-api-key"
}'
```

Example Success Response:
```json
{
  "success": true,
  "message": "Successfully connected to KB server",
  "version": "1.0.0",
  "collections_count": 5
}
```

Example Error Response:
```json
{
  "success": false,
  "message": "Connection timeout - check if KB server is running and URL is correct"
}
```
    """,
    dependencies=[Depends(security)]
)
async def test_kb_connection(
    request: Request,
    test_data: KBTestRequest,
    org: Optional[str] = None
):
    """Test connection to KB server"""
    try:
        # Verify admin access and get organization config
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']
        
        # Get existing KB config to use existing API key if requested
        config = organization.get('config', {})
        existing_kb_config = config.get('kb_server', {})
        
        # Use existing API key if placeholder is sent
        api_key_to_test = test_data.api_key
        if test_data.api_key == 'USE_EXISTING':
            # The stored key is tried against the address in this request, which the caller chooses:
            # a stored copy of the deployment's token is not sent to an address that is not the
            # deployment's KB server (lamb.kb_destination).
            from lamb import kb_destination
            api_key_to_test = kb_destination.withhold_deployment_copy(
                test_data.url, existing_kb_config.get('api_key', ''), organization.get('slug', '')) or ''
            if not api_key_to_test:
                return {
                    "success": False,
                    "message": "No existing API key found. Please enter one to test."
                }
        
        # Validate URL format
        url = test_data.url.rstrip('/')
        if not url.startswith(('http://', 'https://')):
            return {
                "success": False,
                "message": "URL must start with http:// or https://"
            }
        
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                # Test 1: Health endpoint
                health_response = await client.get(f"{url}/health")
                
                if health_response.status_code != 200:
                    return {
                        "success": False,
                        "message": f"KB server health check failed (status: {health_response.status_code})"
                    }
                
                health_data = health_response.json()
                
                # Test 2: Collections endpoint (verifies API key)
                # Use an endpoint that requires authentication to properly validate the API key
                # Try /api/collections first, if that doesn't work, try /database/status
                collections_response = await client.get(
                    f"{url}/api/collections",
                    headers={"Authorization": f"Bearer {api_key_to_test}"}
                )
                
                # If collections endpoint returns 404, try database/status as alternative auth test
                if collections_response.status_code == 404:
                    # Try alternative endpoint that requires auth
                    db_status_response = await client.get(
                        f"{url}/database/status",
                        headers={"Authorization": f"Bearer {api_key_to_test}"}
                    )
                    
                    if db_status_response.status_code == 401:
                        return {
                            "success": False,
                            "message": "API key authentication failed - invalid key"
                        }
                    elif db_status_response.status_code == 403:
                        return {
                            "success": False,
                            "message": "API key authentication failed - insufficient permissions"
                        }
                    elif db_status_response.status_code != 200:
                        return {
                            "success": False,
                            "message": f"API key validation failed (status: {db_status_response.status_code})"
                        }
                    # If database/status returns 200, API key is valid
                    # Collections endpoint might not exist or return 404 for empty collections
                elif collections_response.status_code == 401:
                    return {
                        "success": False,
                        "message": "API key authentication failed - invalid key"
                    }
                elif collections_response.status_code == 403:
                    return {
                        "success": False,
                        "message": "API key authentication failed - insufficient permissions"
                    }
                elif collections_response.status_code != 200:
                    return {
                        "success": False,
                        "message": f"API endpoint test failed (status: {collections_response.status_code})"
                    }
                
                # Success - extract info (only if collections endpoint returned 200)
                if collections_response.status_code == 200:
                    try:
                        collections_response.json()
                    except:
                        pass
                
                return {
                    "success": True,
                    "message": "Successfully connected to KB server",
                    "version": health_data.get('version', 'unknown')
                }
                
        except httpx.TimeoutException:
            return {
                "success": False,
                "message": "Connection timeout - check if KB server is running and URL is correct"
            }
        except httpx.ConnectError:
            return {
                "success": False,
                "message": "Connection refused - check if KB server is running at this URL"
            }
        except Exception as e:
            return {
                "success": False,
                "message": f"Connection test failed: {str(e)}"
            }
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error testing KB connection: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/org-admin/settings/kb",
    tags=["Organization Admin - Settings"],
    summary="Update KB Server Settings",
    description="""Update Knowledge Base server configuration.
    
Connection is tested before saving. If test fails, update is rejected.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/kb' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "url": "http://kb:9090",
  "api_key": "new-api-key",
  "embedding_model": "all-MiniLM-L6-v2",
  "collection_defaults": {
    "chunk_size": 1000,
    "chunk_overlap": 200
  }
}'
```

Example Success Response:
```json
{
  "message": "KB server settings updated successfully"
}
```
    """,
    dependencies=[Depends(security)]
)
async def update_kb_settings(
    request: Request,
    settings: OrgAdminKBSettings,
    org: Optional[str] = None
):
    """Update organization KB server settings"""
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        organization = admin_info['organization']
        
        # Validate URL format
        url = settings.url.rstrip('/')
        if not url.startswith(('http://', 'https://')):
            raise HTTPException(status_code=400, detail="URL must start with http:// or https://")
        
        # Get existing config to preserve API key if not provided
        config = organization.get('config', {})
        existing_kb_config = config.get('kb_server', {})
        # Without a new key the stored one is tried against the new address, which the caller chooses:
        # a stored copy of the deployment's token is not sent to an address that is not the
        # deployment's KB server (lamb.kb_destination).
        from lamb import kb_destination
        api_key_to_test = settings.api_key if settings.api_key else (kb_destination.withhold_deployment_copy(
            url, existing_kb_config.get('api_key', ''), organization.get('slug', '')) or '')
        
        # Mandatory connection test before saving
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                # Test health endpoint
                health_response = await client.get(f"{url}/health")
                
                if health_response.status_code != 200:
                    raise HTTPException(
                        status_code=400,
                        detail=f"KB server health check failed (status: {health_response.status_code})"
                    )
                
                # Test collections endpoint (verifies API key)
                # Use an endpoint that requires authentication to properly validate the API key
                collections_response = await client.get(
                    f"{url}/api/collections",
                    headers={"Authorization": f"Bearer {api_key_to_test}"}
                )
                
                # If collections endpoint returns 404, try database/status as alternative auth test
                if collections_response.status_code == 404:
                    # Try alternative endpoint that requires auth
                    db_status_response = await client.get(
                        f"{url}/database/status",
                        headers={"Authorization": f"Bearer {api_key_to_test}"}
                    )
                    
                    if db_status_response.status_code == 401:
                        raise HTTPException(
                            status_code=400,
                            detail="API key authentication failed - invalid key"
                        )
                    elif db_status_response.status_code == 403:
                        raise HTTPException(
                            status_code=400,
                            detail="API key authentication failed - insufficient permissions"
                        )
                    elif db_status_response.status_code != 200:
                        raise HTTPException(
                            status_code=400,
                            detail=f"API key validation failed (status: {db_status_response.status_code})"
                        )
                    # If database/status returns 200, API key is valid
                elif collections_response.status_code == 401:
                    raise HTTPException(
                        status_code=400,
                        detail="API key authentication failed - invalid key"
                    )
                elif collections_response.status_code == 403:
                    raise HTTPException(
                        status_code=400,
                        detail="API key authentication failed - insufficient permissions"
                    )
                elif collections_response.status_code != 200:
                    raise HTTPException(
                        status_code=400,
                        detail=f"API endpoint test failed (status: {collections_response.status_code})"
                    )
                    
        except httpx.TimeoutException:
            raise HTTPException(
                status_code=400,
                detail="Connection timeout - check if KB server is running and URL is correct"
            )
        except httpx.ConnectError:
            raise HTTPException(
                status_code=400,
                detail="Connection refused - check if KB server is running at this URL"
            )
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Connection test failed: {str(e)}")
        
        # Connection test passed - update configuration
        if 'kb_server' not in config:
            config['kb_server'] = {}
        
        config['kb_server']['url'] = url
        
        # Update API key only if provided
        if settings.api_key:
            config['kb_server']['api_key'] = settings.api_key
        
        # Update embedding model if provided
        if settings.embedding_model:
            config['kb_server']['embedding_model'] = settings.embedding_model
        
        # Update collection defaults if provided
        if settings.collection_defaults:
            config['kb_server']['collection_defaults'] = settings.collection_defaults
        
        # Save configuration
        if not db_manager.update_organization_config(org_id, config):
            raise HTTPException(status_code=500, detail="Failed to update KB settings")
        
        logger.info(f"Organization admin {admin_info['user_email']} updated KB server settings")
        return {"message": "KB server settings updated successfully"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating KB settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/org-admin/settings/kb/embeddings-config",
    tags=["Organization Admin - Settings"],
    summary="Get KB Server Embeddings Configuration",
    description="""Get the current embeddings configuration from the Knowledge Base server.
    
This endpoint proxies the request to the KB server's /config/embeddings endpoint.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/settings/kb/embeddings-config' \\
-H 'Authorization: Bearer <org_admin_token>'
```

Example Success Response:
```json
{
  "vendor": "openai",
  "model": "text-embedding-3-small",
  "api_endpoint": "https://api.openai.com/v1/embeddings",
  "apikey_configured": true,
  "apikey_masked": "sk-proj-********************************OuIbNA",
  "config_source": "env"
}
```
    """,
    dependencies=[Depends(security)]
)
async def get_kb_embeddings_config(request: Request, org: Optional[str] = None):
    """Get KB server embeddings configuration (proxied to KB server)"""
    try:
        # Get organization
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']
        
        # Get KB server config
        config = organization.get('config', {})
        kb_server = config.get('kb_server', {})
        kb_url = kb_server.get('url', '')
        
        if not kb_url:
            raise HTTPException(
                status_code=400,
                detail="KB server URL not configured"
            )
        
        # Proxy request to KB server
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{kb_url}/config/embeddings",
                headers={"Authorization": f"Bearer {_kb_token(kb_url, kb_server, organization)}"}
            )
            
            if response.status_code != 200:
                raise HTTPException(
                    status_code=response.status_code,
                    detail=f"KB server returned error: {response.text}"
                )
            
            return response.json()
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting KB embeddings config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


class KbEmbeddingsConfigUpdate(BaseModel):
    """Schema for updating KB server embeddings configuration"""
    vendor: Optional[str] = Field(None, description="Embeddings vendor")
    model: Optional[str] = Field(None, description="Model name")
    api_endpoint: Optional[str] = Field(None, description="API endpoint URL")
    apikey: Optional[str] = Field(None, description="API key for the embeddings service")
    apply_to_all_kb: Optional[bool] = Field(False, description="Apply this API key to all existing KB collections")


@router.put(
    "/org-admin/settings/kb/embeddings-config",
    tags=["Organization Admin - Settings"],
    summary="Update KB Server Embeddings Configuration",
    description="""Update the embeddings configuration on the Knowledge Base server.
    
This endpoint proxies the request to the KB server's PUT /config/embeddings endpoint.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/kb/embeddings-config' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{"apikey": "sk-new-key-here"}'
```

Example Success Response:
```json
{
  "message": "Embeddings configuration updated successfully"
}
```
    """,
    dependencies=[Depends(security)]
)
async def update_kb_embeddings_config(
    request: Request,
    config_update: KbEmbeddingsConfigUpdate,
    org: Optional[str] = None
):
    """Update KB server embeddings configuration (proxied to KB server)"""
    try:
        # Get organization
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']
        
        # Get KB server config
        config = organization.get('config', {})
        kb_server = config.get('kb_server', {})
        kb_url = kb_server.get('url', '')
        
        if not kb_url:
            raise HTTPException(
                status_code=400,
                detail="KB server URL not configured"
            )

        # The embeddings configuration of a KB server applies to every organization that uses it.
        # On the deployment's own KB server only the system administrator changes it.
        from lamb import kb_destination
        if kb_destination.is_deployment_kb(kb_url) and admin_info.get('role') != 'system_admin':
            raise HTTPException(
                status_code=403,
                detail="The embeddings configuration of the shared KB server is changed by the system administrator"
            )
        
        # Build payload with only provided fields
        payload = {}
        if config_update.vendor is not None:
            payload['vendor'] = config_update.vendor
        if config_update.model is not None:
            payload['model'] = config_update.model
        if config_update.api_endpoint is not None:
            payload['api_endpoint'] = config_update.api_endpoint
        if config_update.apikey is not None:
            payload['apikey'] = config_update.apikey
        if config_update.apply_to_all_kb is not None:
            payload['apply_to_all_kb'] = config_update.apply_to_all_kb
        
        # Proxy request to KB server
        async with httpx.AsyncClient() as client:
            # First, update the config
            response = await client.put(
                f"{kb_url}/config/embeddings",
                json=payload,
                headers={"Authorization": f"Bearer {_kb_token(kb_url, kb_server, organization)}"}
            )
            
            if response.status_code != 200:
                raise HTTPException(
                    status_code=response.status_code,
                    detail=f"KB server returned error: {response.text}"
                )
            
            # If apply_to_all_kb is True, also update all existing KB collections
            bulk_update_result = None
            if config_update.apply_to_all_kb and config_update.apikey:
                bulk_response = await client.put(
                    f"{kb_url}/collections/owner/{organization['id']}/embeddings",
                    json={
                        "embeddings_model": {
                            "apikey": config_update.apikey
                        }
                    },
                    headers={"Authorization": f"Bearer {_kb_token(kb_url, kb_server, organization)}"}
                )
                
                if bulk_response.status_code == 200:
                    bulk_update_result = bulk_response.json()
                    logger.info(f"Organization admin {admin_info['user_email']} applied new API key to {bulk_update_result.get('updated', 0)} KB collections")
                else:
                    logger.warning(f"Bulk update failed with status {bulk_response.status_code}: {bulk_response.text}")
            
            logger.info(f"Organization admin {admin_info['user_email']} updated KB server embeddings config")
            return {
                "message": "Embeddings configuration updated successfully",
                "bulk_update": bulk_update_result
            }
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating KB embeddings config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# LTI CREATOR KEY MANAGEMENT
# These endpoints allow organization admins to manage LTI creator access keys
# ============================================================================

class LtiCreatorKeySettings(BaseModel):
    """Settings for LTI creator key"""
    oauth_consumer_key: Optional[str] = Field(None, description="OAuth consumer key (unique across orgs)")
    oauth_consumer_secret: Optional[str] = Field(None, description="OAuth consumer secret")
    enabled: Optional[bool] = Field(None, description="Whether LTI creator access is enabled")

class LtiCreatorKeyResponse(BaseModel):
    """Response for LTI creator key info"""
    has_key: bool
    oauth_consumer_key: Optional[str] = None
    enabled: bool = False
    launch_url: Optional[str] = None
    created_at: Optional[int] = None


@router.get(
    "/org-admin/settings/lti-creator",
    tags=["Organization Admin - Settings"],
    summary="Get LTI Creator Key Settings",
    description="""Get the current LTI creator key configuration for the organization.
    
LTI creator keys allow users to log into the LAMB Creator Interface via LTI from their LMS.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/settings/lti-creator' \\
-H 'Authorization: Bearer <org_admin_token>'
```

Example Response:
```json
{
  "has_key": true,
  "oauth_consumer_key": "myorg_creator",
  "enabled": true,
  "launch_url": "https://lamb.example.edu/lamb/v1/lti_creator/launch",
  "created_at": 1678886400
}
```
    """,
    dependencies=[Depends(security)]
)
async def get_lti_creator_settings(request: Request, org: Optional[str] = None):
    """Get LTI creator key settings for the organization"""
    try:
        # Get organization
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        organization = admin_info['organization']
        
        # System org cannot have LTI creator keys
        if organization.get('is_system'):
            return LtiCreatorKeyResponse(
                has_key=False,
                enabled=False,
                launch_url=None
            )
        
        # Get LTI creator key
        lti_key = db_manager.get_lti_creator_key(org_id)
        
        if not lti_key:
            return LtiCreatorKeyResponse(
                has_key=False,
                enabled=False,
                launch_url=None
            )
        
        # Build launch URL
        import os
        public_base_url = os.getenv("LAMB_PUBLIC_BASE_URL", "").strip().rstrip("/")
        launch_url = f"{public_base_url}/lamb/v1/lti_creator/launch" if public_base_url else None
        
        return LtiCreatorKeyResponse(
            has_key=True,
            oauth_consumer_key=lti_key['oauth_consumer_key'],
            enabled=lti_key['enabled'],
            launch_url=launch_url,
            created_at=lti_key['created_at']
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting LTI creator settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/org-admin/settings/lti-creator",
    tags=["Organization Admin - Settings"],
    summary="Update LTI Creator Key Settings",
    description="""Create or update LTI creator key for the organization.

The oauth_consumer_key must be unique across all organizations. A recommended format is:
`{org_slug}_{custom_name}` (e.g., "engineering_creator").

Note: System organization cannot have LTI creator keys.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/lti-creator' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "oauth_consumer_key": "myorg_creator",
  "oauth_consumer_secret": "my-secret-key-here",
  "enabled": true
}'
```

Example Response:
```json
{
  "message": "LTI creator key updated successfully",
  "oauth_consumer_key": "myorg_creator",
  "launch_url": "https://lamb.example.edu/lamb/v1/lti_creator/launch"
}
```
    """,
    dependencies=[Depends(security)]
)
async def update_lti_creator_settings(
    request: Request,
    settings: LtiCreatorKeySettings,
    org: Optional[str] = None
):
    """Create or update LTI creator key for the organization"""
    try:
        # Get organization
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        organization = admin_info['organization']
        
        # System org cannot have LTI creator keys
        if organization.get('is_system'):
            raise HTTPException(
                status_code=400, 
                detail="System organization cannot have LTI creator keys"
            )
        
        # Check if key already exists
        existing_key = db_manager.get_lti_creator_key(org_id)

        # A new secret, or a new key next to the stored secret, must leave a secret that proves something.
        from lamb import lti_security
        candidate_key = settings.oauth_consumer_key or (existing_key or {}).get('oauth_consumer_key')
        candidate_secret = settings.oauth_consumer_secret or (existing_key or {}).get('oauth_consumer_secret')
        if (settings.oauth_consumer_secret or settings.oauth_consumer_key) and candidate_secret:
            minimum = (lti_security.MIN_SECRET_LENGTH if settings.oauth_consumer_secret
                       else lti_security.MIN_ACCEPTED_SECRET_LENGTH)
            problem = lti_security.secret_problem(candidate_secret, candidate_key, minimum=minimum)
            if problem:
                raise HTTPException(status_code=400, detail=f"This LTI secret cannot be used: {problem}.")

        if existing_key:
            # Update existing key
            success = db_manager.update_lti_creator_key(
                organization_id=org_id,
                oauth_consumer_key=settings.oauth_consumer_key,
                oauth_consumer_secret=settings.oauth_consumer_secret,
                enabled=settings.enabled
            )
            
            if not success:
                raise HTTPException(
                    status_code=400, 
                    detail="Failed to update LTI creator key. The consumer key may already be in use."
                )
            
            message = "LTI creator key updated successfully"
        else:
            # Create new key
            if not settings.oauth_consumer_key or not settings.oauth_consumer_secret:
                raise HTTPException(
                    status_code=400,
                    detail="Both oauth_consumer_key and oauth_consumer_secret are required to create a new LTI creator key"
                )
            
            key_id = db_manager.create_lti_creator_key(
                organization_id=org_id,
                oauth_consumer_key=settings.oauth_consumer_key,
                oauth_consumer_secret=settings.oauth_consumer_secret,
                enabled=settings.enabled if settings.enabled is not None else True
            )
            
            if not key_id:
                raise HTTPException(
                    status_code=400,
                    detail="Failed to create LTI creator key. The consumer key may already be in use."
                )
            
            message = "LTI creator key created successfully"
        
        # Build launch URL
        import os
        public_base_url = os.getenv("LAMB_PUBLIC_BASE_URL", "").strip().rstrip("/")
        launch_url = f"{public_base_url}/lamb/v1/lti_creator/launch" if public_base_url else None
        
        # Get final key for response
        final_key = db_manager.get_lti_creator_key(org_id)
        
        logger.info(f"Organization admin {admin_info['user_email']} updated LTI creator key")
        return {
            "message": message,
            "oauth_consumer_key": final_key['oauth_consumer_key'] if final_key else settings.oauth_consumer_key,
            "launch_url": launch_url
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating LTI creator settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete(
    "/org-admin/settings/lti-creator",
    tags=["Organization Admin - Settings"],
    summary="Delete LTI Creator Key",
    description="""Delete the LTI creator key for the organization.

This will disable LTI creator access for the organization.
Existing LTI creator users will no longer be able to log in via LTI.

Example Request:
```bash
curl -X DELETE 'http://localhost:8000/creator/admin/org-admin/settings/lti-creator' \\
-H 'Authorization: Bearer <org_admin_token>'
```
    """,
    dependencies=[Depends(security)]
)
async def delete_lti_creator_settings(request: Request, org: Optional[str] = None):
    """Delete LTI creator key for the organization"""
    try:
        # Get organization
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        
        # Delete the key
        success = db_manager.delete_lti_creator_key(org_id)
        
        if not success:
            raise HTTPException(
                status_code=404,
                detail="No LTI creator key found for this organization"
            )
        
        logger.info(f"Organization admin {admin_info['user_email']} deleted LTI creator key")
        return {"message": "LTI creator key deleted successfully"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting LTI creator settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# ORGANIZATION ADMIN ASSISTANT MANAGEMENT ENDPOINTS
# These endpoints allow organization admins to view and manage access to 
# assistants within their organization
# ============================================================================

class AssistantAccessUpdate(BaseModel):
    user_emails: List[str] = Field(..., description="List of user emails to grant/revoke access")
    action: str = Field(..., description="Action to perform: 'grant' or 'revoke'")

class AssistantListItem(BaseModel):
    id: int
    name: str
    description: Optional[str]
    owner: str
    published: bool
    group_id: Optional[str]
    created_at: int

class AssistantAccessInfo(BaseModel):
    assistant: AssistantListItem
    users_with_access: List[str]  # emails
    organization_users: List[Dict[str, Any]]  # all org users for selection

class AssistantUsageItem(AssistantListItem):
    organization: str
    chat_count: int
    message_count: Optional[int]
    unique_users: int
    last_activity: Optional[int]
    share_count: int


class AssistantUsageList(BaseModel):
    assistants: List[AssistantUsageItem]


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
    if not auth.is_system_admin and not auth.is_org_admin:
        raise HTTPException(403, "Organization admin privileges required")
    if all_organizations and not auth.is_system_admin:
        raise HTTPException(403, "System administrator privileges required")
    if all_organizations and org is not None:
        raise HTTPException(422, "Select one organization or all organizations")
    if all_organizations:
        target_id = None
    elif org:
        target = await run_in_threadpool(db_manager.get_organization_by_slug, org)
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
            assistant_usage, db_manager, target_id, all_organizations=all_organizations,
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
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        
        # Get assistant and verify it belongs to this organization
        assistants = db_manager.get_assistants_by_organization(org_id)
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
        org_users = db_manager.get_organization_users(org_id)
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
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        
        # Validate action
        if access_update.action not in ['grant', 'revoke']:
            raise HTTPException(
                status_code=400, 
                detail="Action must be 'grant' or 'revoke'"
            )
        
        # Get assistant and verify it belongs to this organization
        assistants = db_manager.get_assistants_by_organization(org_id)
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

# Assistant Defaults Management Endpoints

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
    require_defaults_admin(auth, slug)
    try:
        
        # Use OrganizationService instead of HTTP call
        org_service = OrganizationService()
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
    require_defaults_admin(auth, slug)
    try:
        
        body = await read_defaults(request)

        # Use OrganizationService instead of HTTP call
        org_service = OrganizationService()
        updated_defaults = org_service.update_assistant_defaults(slug, body)
        
        if updated_defaults is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        
        return {"success": True, "assistant_defaults": updated_defaults}
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating assistant defaults for {slug}: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# System Statistics Response Model
class SystemStatsResponse(BaseModel):
    users: Dict[str, int] = Field(..., description="User statistics")
    organizations: Dict[str, int] = Field(..., description="Organization statistics")
    assistants: Dict[str, int] = Field(..., description="Assistant statistics")
    knowledge_bases: Dict[str, int] = Field(..., description="Knowledge base statistics")
    rubrics: Dict[str, int] = Field(..., description="Rubric statistics")
    templates: Dict[str, int] = Field(..., description="Prompt template statistics")


@router.get(
    "/system-stats",
    tags=["System Administration"],
    summary="Get System-Wide Statistics",
    description="""Get comprehensive statistics for the entire LAMB system including counts
of users, organizations, assistants, knowledge bases, rubrics, and prompt templates.

**Requires:** System administrator privileges

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/system-stats' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "users": {
    "total": 150,
    "enabled": 145,
    "disabled": 5,
    "creators": 50,
    "end_users": 100
  },
  "organizations": {
    "total": 10,
    "active": 8,
    "inactive": 2
  },
  "assistants": {
    "total": 250,
    "published": 120,
    "unpublished": 130
  },
  "knowledge_bases": {
    "total": 80,
    "shared": 25
  },
  "rubrics": {
    "total": 45,
    "public": 15
  },
  "templates": {
    "total": 60,
    "shared": 20
  }
}
```
    """,
    response_model=SystemStatsResponse,
    dependencies=[Depends(security)],
    responses={
        200: {"model": SystemStatsResponse, "description": "System statistics retrieved successfully"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def get_system_stats(request: Request):
    """Get system-wide statistics for admin dashboard"""
    try:
        # Verify admin access
        await verify_admin_access(request)
        
        connection = db_manager.get_connection()
        if not connection:
            raise HTTPException(status_code=500, detail="Database connection failed")
        
        try:
            cursor = connection.cursor()
            table_prefix = db_manager.table_prefix
            
            # User statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}Creator_users")
            total_users = cursor.fetchone()[0]
            
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}Creator_users WHERE enabled = 1")
            enabled_users = cursor.fetchone()[0]
            
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}Creator_users WHERE user_type = 'creator'")
            creator_users = cursor.fetchone()[0]
            
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}Creator_users WHERE user_type = 'end_user'")
            end_users = cursor.fetchone()[0]
            
            # Organization statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}organizations")
            total_orgs = cursor.fetchone()[0]
            
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}organizations WHERE status = 'active'")
            active_orgs = cursor.fetchone()[0]
            
            # Assistant statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}assistants")
            total_assistants = cursor.fetchone()[0]
            
            # Published assistants are those with a valid entry in assistant_publish table
            cursor.execute(f"""
                SELECT COUNT(DISTINCT a.id) FROM {table_prefix}assistants a
                INNER JOIN {table_prefix}assistant_publish p ON a.id = p.assistant_id
                WHERE p.oauth_consumer_name IS NOT NULL AND p.oauth_consumer_name != 'null'
            """)
            published_assistants = cursor.fetchone()[0]
            
            # Knowledge base statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}kb_registry")
            total_kbs = cursor.fetchone()[0]
            
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}kb_registry WHERE is_shared = 1")
            shared_kbs = cursor.fetchone()[0]
            
            # Rubric statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}rubrics")
            total_rubrics = cursor.fetchone()[0]
            
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}rubrics WHERE is_public = 1")
            public_rubrics = cursor.fetchone()[0]
            
            # Prompt template statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}prompt_templates")
            total_templates = cursor.fetchone()[0]
            
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}prompt_templates WHERE is_shared = 1")
            shared_templates = cursor.fetchone()[0]
            
            return {
                "users": {
                    "total": total_users,
                    "enabled": enabled_users,
                    "disabled": total_users - enabled_users,
                    "creators": creator_users,
                    "end_users": end_users
                },
                "organizations": {
                    "total": total_orgs,
                    "active": active_orgs,
                    "inactive": total_orgs - active_orgs
                },
                "assistants": {
                    "total": total_assistants,
                    "published": published_assistants,
                    "unpublished": total_assistants - published_assistants
                },
                "knowledge_bases": {
                    "total": total_kbs,
                    "shared": shared_kbs
                },
                "rubrics": {
                    "total": total_rubrics,
                    "public": public_rubrics
                },
                "templates": {
                    "total": total_templates,
                    "shared": shared_templates
                }
            }
            
        finally:
            connection.close()
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting system stats: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# =============================================================================
# User Profile — aggregated resource overview
# =============================================================================

@router.get(
    "/users/{user_id}/profile",
    tags=["System Administration", "User Management"],
    summary="Get User Profile (Resource Overview)",
    description="""Get a comprehensive profile for a specific user, including all owned resources
(assistants, knowledge bases, rubrics, templates) and resources shared with them.

**Access control:**
- **System admin**: can view any user's profile
- **Org admin**: can view profiles of users in their organization
- **Regular user**: can view their own profile

Example Request:
```bash
curl -X GET 'http://localhost:9099/creator/admin/users/42/profile' \\
-H 'Authorization: Bearer <token>'
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "User profile retrieved successfully"},
        401: {"description": "Authentication required"},
        403: {"description": "Insufficient privileges"},
        404: {"description": "User not found"},
        500: {"description": "Internal server error"}
    }
)
async def get_user_profile(request: Request, user_id: int, auth: AuthContext = Depends(get_auth_context)):
    """Get comprehensive user profile with all resources."""
    try:
        caller = auth.user
        caller_id = caller.get('id')

        # Access control: system admin, org admin for their org, or self
        if auth.is_system_admin:
            pass
        elif caller_id == user_id:
            pass
        else:
            if auth.is_org_admin:
                target_user = db_manager.get_creator_user_by_id(user_id)
                if not target_user or target_user.get('organization_id') != auth.organization.get('id'):
                    raise HTTPException(
                        status_code=403,
                        detail="Can only view profiles of users in your organization"
                    )
            else:
                raise HTTPException(status_code=403, detail="Insufficient privileges")

        # Fetch the profile
        profile = await run_in_threadpool(db_manager.get_user_profile, user_id)
        if not profile:
            raise HTTPException(status_code=404, detail="User not found")

        if auth.is_system_admin or auth.is_org_admin:
            org_id = (profile.get("organization") or {}).get("id")
            if not auth.is_system_admin and (not org_id or org_id != auth.organization.get("id")):
                raise HTTPException(403, "Access denied for this organization")
            try:
                await run_in_threadpool(add_profile_usage, db_manager, profile)
            except sqlite3.Error:
                # The profile remains useful while statistics are temporarily unavailable.
                logger.warning("Could not read usage for the administrator's user detail view")
        return profile

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting user profile for user {user_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


# =============================================================================
# Unified LTI Global Config & Activity Management
# =============================================================================

@router.get(
    "/lti-global-config",
    tags=["Admin - LTI"],
    summary="Get global LTI configuration",
    description="Get the global LTI consumer key/secret. System admin only.",
    dependencies=[Depends(security)]
)
async def get_lti_global_config(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Get global LTI credentials (secret is masked)."""
    try:
        auth.require_system_admin()

        import os
        public_base = os.getenv("LAMB_PUBLIC_BASE_URL", "").strip().rstrip("/")
        launch_url = f"{public_base}/lamb/v1/lti/launch" if public_base else None
        config = db_manager.get_lti_global_config()
        if config:
            return {
                "source": "database",
                "launch_url": launch_url,
                "oauth_consumer_key": config["oauth_consumer_key"],
                "oauth_consumer_secret_masked": "********",   # no part of the secret leaves the server
                "oauth_consumer_secret_set": bool(config["oauth_consumer_secret"]),
                "updated_at": config.get("updated_at"),
                "updated_by": config.get("updated_by"),
            }

        env_key = os.getenv("LTI_GLOBAL_CONSUMER_KEY", "lamb")
        env_secret = os.getenv("LTI_GLOBAL_SECRET") or os.getenv("LTI_SECRET", "")
        return {
            "source": "environment",
            "launch_url": launch_url,
            "oauth_consumer_key": env_key,
            "oauth_consumer_secret_masked": "********" if env_secret else "(not set)",
            "oauth_consumer_secret_set": bool(env_secret),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting LTI global config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/lti-global-config",
    tags=["Admin - LTI"],
    summary="Update global LTI configuration",
    description="Set or update the global LTI consumer key/secret. System admin only. DB values override .env.",
    dependencies=[Depends(security)]
)
async def update_lti_global_config(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Update global LTI credentials in the database."""
    try:
        auth.require_system_admin()

        body = await read_object(request)
        text_fields(body, "oauth_consumer_key", "oauth_consumer_secret")
        key = body.get("oauth_consumer_key", "").strip()
        secret = body.get("oauth_consumer_secret", "").strip()
        if not key or not secret:
            raise HTTPException(status_code=400, detail="Both oauth_consumer_key and oauth_consumer_secret are required")

        from lamb import lti_security
        problem = lti_security.secret_problem(secret, key, minimum=lti_security.MIN_SECRET_LENGTH)
        if problem:
            raise HTTPException(status_code=400, detail=f"This LTI secret cannot be used: {problem}.")

        admin_email = auth.user.get("email", "")
        success = db_manager.set_lti_global_config(key, secret, updated_by=admin_email)
        if not success:
            raise HTTPException(status_code=500, detail="Failed to update LTI config")

        return {"success": True, "oauth_consumer_key": key}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating LTI global config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/lti-activities",
    tags=["Organization Admin - LTI"],
    summary="List LTI activities for organization",
    description="Get all unified LTI activities bound to the admin's organization.",
    dependencies=[Depends(security)]
)
async def list_lti_activities(request: Request, org: Optional[str] = None, auth: AuthContext = Depends(get_auth_context)):
    """List all LTI activities for the org admin's organization."""
    try:
        # Determine target org
        if org:
            target_org = db_manager.get_organization_by_slug(org)
            if not target_org:
                raise HTTPException(status_code=404, detail="Organization not found")
            org_id = target_org['id']
        else:
            org_id = auth.organization.get('id')

        # Check admin access via AuthContext
        if not (auth.is_system_admin or auth.is_org_admin):
            raise HTTPException(status_code=403, detail="Organization admin required")

        if org_id != auth.organization.get('id') and not auth.is_system_admin:
            raise HTTPException(403, 'Organization access required')
        activities = db_manager.get_lti_activities_by_org(org_id)

        # Enrich with assistant counts
        for act in activities:
            assistants = db_manager.get_activity_assistants(act['id'])
            act['assistant_count'] = len(assistants)
            act['assistants'] = [{'id': a['id'], 'name': a['name']} for a in assistants]

        return {"activities": activities, "count": len(activities)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing LTI activities: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/lti-activities/{activity_id}",
    tags=["Organization Admin - LTI"],
    summary="Update LTI activity",
    description="Update an LTI activity's name or status. Org admin only.",
    dependencies=[Depends(security)]
)
async def update_lti_activity(activity_id: int, request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Update an LTI activity (name, status)."""
    try:
        body = await read_object(request)

        # Get activity and verify org admin access
        from lamb.database_manager import LambDatabaseManager
        _db = LambDatabaseManager()
        connection = _db.get_connection()
        if not connection:
            raise HTTPException(status_code=500, detail="Database error")
        try:
            cursor = connection.cursor()
            cursor.execute(f"SELECT * FROM {_db.table_prefix}lti_activities WHERE id = ?", (activity_id,))
            row = cursor.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Activity not found")
            columns = [col[0] for col in cursor.description]
            activity = dict(zip(columns, row))
        finally:
            connection.close()

        # Check admin access via AuthContext
        if not (auth.is_system_admin or auth.is_org_admin):
            raise HTTPException(status_code=403, detail="Organization admin required")

        from lamb.activity_access import is_owner
        if not is_owner(activity, auth.user):
            raise HTTPException(403, 'Only the activity owner can change settings')

        text_fields(body, "activity_name", "status")
        if "activity_name" in body and not body["activity_name"].strip():
            invalid("activity_name", "Give this learning activity a name.")
        if "status" in body and body["status"] not in ("active", "disabled"):
            invalid("status", "Use active or disabled for the activity status.")
        updates = {key: body[key] for key in ("activity_name", "status") if key in body}
        if not updates:
            invalid("body", "Provide a learning activity name or status.")
        _db.update_lti_activity(activity_id, **updates)

        return {"success": True, "activity_id": activity_id}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating LTI activity: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Cost / token usage overview (system admin only)
# ---------------------------------------------------------------------------

@router.get(
    "/cost-overview",
    tags=["Organization Management"],
    summary="Get costs for personal assistants and aggregate Team usage (Admin Only)",
    description="Shows personal assistants. If Teams have usage, adds their combined costs and tokens to team_totals.",
    dependencies=[Depends(security)],
    responses={
        401: {"description": "Invalid authentication"},
        403: {"description": "System admin required"},
    }
)
async def get_cost_overview(request: Request):
    """Keep Team consumption in the totals without identifying private resources."""
    try:
        await verify_admin_access(request)

        rows = db_manager.get_all_assistants_with_usage()

        result = []
        team_totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cost_usd": 0.0}
        for row in rows:
            if team_owner(row.get("owner")):
                for key in team_totals:
                    team_totals[key] += row[key] or 0
                continue
            # Parse quota fields from api_callback JSON
            raw_meta = row.get("api_callback") or "{}"
            try:
                metadata = json.loads(raw_meta) if isinstance(raw_meta, str) else (raw_meta or {})
            except Exception:
                metadata = {}

            quota_obj = metadata.get("quota", {})
            if isinstance(quota_obj, bool):
                quota_enabled = quota_obj
                cost_limit_usd = None
            else:
                quota_enabled = bool(quota_obj.get("enabled", False))
                # Safely parse the DB stored limit
                raw_cl = quota_obj.get("cost_limit_usd")
                if raw_cl is not None and str(raw_cl).strip() != "":
                    try:
                        cost_limit_usd = float(raw_cl)
                    except ValueError:
                        cost_limit_usd = None
                else:
                    cost_limit_usd = None

            cost_usd = row["cost_usd"]
            quota_exceeded = (
                quota_enabled
                and cost_limit_usd is not None
                and cost_usd >= cost_limit_usd
            )

            # Determine model/provider from metadata connector config
            model_name = metadata.get("llm") or ""
            connector = metadata.get("connector") or ""

            alert_thresholds = []
            if row.get("thresholds_config"):
                try:
                    tc = json.loads(row["thresholds_config"])
                    if isinstance(tc, list):
                        alert_thresholds = tc
                    elif isinstance(tc, dict):
                        alert_thresholds = tc.get("alert_percentages", [])
                except Exception:
                    pass
            
            if not alert_thresholds and isinstance(quota_obj, dict):
                alert_thresholds = quota_obj.get("alert_thresholds", [])

            result.append({
                "id": row["id"],
                "name": row["name"],
                "owner": row["owner"],
                "organization_name": row["organization_name"],
                "model_name": model_name,
                "provider": connector,
                "prompt_tokens": row["prompt_tokens"],
                "completion_tokens": row["completion_tokens"],
                "total_tokens": row["total_tokens"],
                "cost_usd": round(cost_usd, 6),
                "quota_enabled": quota_enabled,
                "cost_limit_usd": cost_limit_usd,
                "alert_thresholds": alert_thresholds,
                "quota_exceeded": quota_exceeded,
            })

        team_totals["cost_usd"] = round(team_totals["cost_usd"], 6)
        overview = {"assistants": result, "count": len(result)}
        if any(team_totals.values()):
            overview["team_totals"] = team_totals
        return overview
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching cost overview: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


class QuotaUpdate(BaseModel):
    enabled: bool = Field(..., description="Whether quota enforcement is active")
    cost_limit_usd: Optional[float] = Field(None, description="Spending cap in USD (omit or null for no limit)")
    alert_thresholds: Optional[List[float]] = Field(None, description="List of alert percentages (e.g., [50, 80])")

@router.put(
    "/assistant/{assistant_id}/quota",
    tags=["Organization Management"],
    summary="Update quota config for an assistant (Admin Only)",
    description="Enable or disable quota enforcement, set the USD cost cap, and configure alert thresholds. System admin only.",
    dependencies=[Depends(security)],
    responses={
        401: {"description": "Invalid authentication"},
        403: {"description": "System admin required"},
        404: {"description": "Assistant not found"},
    }
)
async def update_assistant_quota(assistant_id: int, body: QuotaUpdate, request: Request):
    """Set or update the quota configuration for a single assistant. System admin only."""
    try:
        await verify_admin_access(request)

        # Verify assistant exists
        assistant_data = db_manager.get_assistant_by_id_with_publication(assistant_id)
        if not assistant_data or team_owner(assistant_data.get("owner")):
            raise HTTPException(status_code=404, detail="Assistant not found")

        success = db_manager.update_assistant_quota(
            assistant_id=assistant_id,
            enabled=body.enabled,
            cost_limit_usd=body.cost_limit_usd,
            alert_thresholds=body.alert_thresholds
        )
        if not success:
            raise HTTPException(status_code=500, detail="Failed to update quota")

        # Return the updated usage+quota state
        cost_usd = db_manager.get_assistant_cost_usd(assistant_id)
        quota_exceeded = body.enabled and body.cost_limit_usd is not None and cost_usd >= body.cost_limit_usd
        return {
            "success": True,
            "assistant_id": assistant_id,
            "quota": {
                "enabled": body.enabled,
                "cost_limit_usd": body.cost_limit_usd,
                "alert_thresholds": body.alert_thresholds or [],
            },
            "quota_exceeded": quota_exceeded,
            "spend_usd": round(cost_usd, 6),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating quota for assistant {assistant_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))




async def _agent_settings_admin(request, org):
    target = db_manager.get_organization_by_slug(org) if org else None
    if org and not target:
        raise HTTPException(404, 'Organization not found')
    return await verify_organization_admin_access(request, target['id'] if target else None)


@router.get('/org-admin/settings/aac', dependencies=[Depends(security)])
async def get_agent_settings(request: Request, org: Optional[str] = None):
    from lamb.aac.preferences import agent_settings, LANGUAGES
    admin = await _agent_settings_admin(request, org)
    config = admin['organization'].get('config', {})
    setup = config.get('setups', {}).get('default', {})
    providers = setup.get('providers', {})
    choices = {name: list(dict.fromkeys((p.get('models') or []) + ([p['default_model']] if p.get('default_model') else [])))
               for name, p in providers.items() if name in ('openai', 'ollama') and p.get('enabled') is not False}
    from lamb.aac.pack_loader import settings_packs, selected_line, development_mode
    warnings = []
    try:
        stored_settings = agent_settings(config)
    except ValueError as exc:
        stored_settings = {}
        warnings.append(str(exc))
    packs = settings_packs(stored_settings)
    warnings += packs['warnings']
    # Settings saved before the lines existed are shown as the line they now follow.
    shown = {key: value for key, value in stored_settings.items() if key not in ('pack_channel', 'pack_version')}
    shown.update(pack_line=selected_line(stored_settings), pack_dev_mode=development_mode(stored_settings))
    retired = stored_settings.get('pack_version') or None
    from lamb.aac.authorization import allowed_commands
    from lamb.aac.contract import command_reference
    from lamb.aac.context_budget import endpoint_id, configured
    endpoints = {key: endpoint_id(key, providers[key].get('base_url')) for key in choices}
    if shown.get("context_budget") is not None:
        try:
            configured(shown, setup)
        except ValueError as exc:
            warnings.append(str(exc))
    return {'settings': shown, 'warnings': warnings, 'models': choices, 'context_endpoints': endpoints,
            'inherited_model': setup.get('global_default_model', {}), 'languages': LANGUAGES,
            'pack_lines': packs['pack_lines'], 'pack_resolution': packs['pack_resolution'],
            # An exact version chosen earlier is no longer honoured; the form says so until the settings are saved.
            'pack_notice': {'retired_version': retired, 'line': shown['pack_line']} if retired else None,
            # Tools are LAMB's, not the pack's: the same for every line.
            'tools_reference': command_reference(allowed_commands(['creator', 'lti', 'org_admin', 'admin']))}


@router.put('/org-admin/settings/aac', dependencies=[Depends(security)])
async def update_agent_settings(request: Request, settings: Dict[str, Any], org: Optional[str] = None):
    from copy import deepcopy
    from lamb.aac.preferences import validate_settings
    admin = await _agent_settings_admin(request, org)
    config = deepcopy(admin['organization'].get('config', {}))
    setup = config.setdefault('setups', {}).setdefault('default', {})
    try:
        # Clients predating this option omit it. They cannot silently clear
        # an active limit or apply it to a newly selected endpoint.
        previous = setup.get('aac')
        if ('context_budget' not in settings and isinstance(previous, dict)
                and previous.get('context_budget') is not None):
            settings = {**settings, 'context_budget': previous['context_budget']}
        validated = validate_settings(settings, setup.get('providers', {}))
        if 'context_budget' in validated:
            from lamb.aac.context_budget import configured
            configured(validated, setup)
        from lamb.aac.pack_loader import load_pack
        load_pack(validated)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    setup['aac'] = validated
    if not db_manager.update_organization_config(admin['organization_id'], config):
        raise HTTPException(500, 'Failed to save agent settings')
    from lamb.aac.pack_loader import settings_packs
    return {'settings': validated, **settings_packs(validated)}


@router.get('/org-admin/settings/moodle', dependencies=[Depends(security)])
async def get_moodle_settings(request: Request, org: Optional[str] = None):
    from lamb.moodle.policy import MoodlePolicy, MoodleConfigurationError
    from lamb.moodle.router import settings_view, PRIVACY_NOTICE
    admin = await _agent_settings_admin(request, org)
    try:
        settings = settings_view(MoodlePolicy.from_config(admin['organization'].get('config', {})))
    except MoodleConfigurationError as exc:
        raise HTTPException(503, str(exc)) from None
    return {'settings': settings, 'privacy_notice': PRIVACY_NOTICE}


@router.put('/org-admin/settings/moodle', dependencies=[Depends(security)])
async def update_moodle_settings(request: Request, org: Optional[str] = None):
    import json
    import time
    from pydantic import ValidationError
    from lamb.moodle.policy import MoodlePolicy, MoodleConfigurationError
    from lamb.moodle.router import SettingsBody, settings_view, PRIVACY_NOTICE
    admin = await _agent_settings_admin(request, org)
    try:
        proposed = SettingsBody.model_validate(await request.json())
        settings = settings_view(MoodlePolicy.from_config({'moodle': proposed.model_dump()}))
    except (ValueError, ValidationError, MoodleConfigurationError):
        raise HTTPException(400, 'Invalid Moodle settings') from None
    connection = db_manager.get_connection()
    if connection is None:
        raise HTTPException(503, 'Organization settings storage is unavailable')
    try:
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute(f'SELECT config FROM {db_manager.table_prefix}organizations WHERE id=? AND status=?',
                                     (admin['organization_id'], 'active')).fetchone()
            if row is None:
                raise HTTPException(404, 'Organization not found')
            config = json.loads(row[0]) if row[0] else {}
            config['moodle'] = settings
            connection.execute(f'UPDATE {db_manager.table_prefix}organizations SET config=?, updated_at=? WHERE id=?',
                               (json.dumps(config), int(time.time()), admin['organization_id']))
    finally:
        connection.close()
    return {'settings': settings, 'privacy_notice': PRIVACY_NOTICE}


# ── token-dealer (LLM access): organization policy and usage ──
# The org admin sets the policy; the system admin also sets the proxy connection.
def _token_dealer_proxy_models(config):
    from lamb.token_dealer.proxy_client import ProxyClient, ProxyError
    from lamb.token_dealer.settings import from_org_config, SettingsError
    try:
        s = from_org_config(config)
    except SettingsError:
        return None, 'invalid settings'
    if not (s.proxy_url and s.proxy_admin_key):
        return None, 'not connected'
    client = ProxyClient(s.proxy_url, s.proxy_admin_key, timeout=5.0)
    try:
        return client.list_models(), 'reachable'
    except ProxyError:
        return None, 'unreachable'
    finally:
        client.close()


def _token_dealer_response(organization, role):
    from lamb.token_dealer.admin import settings_view
    from lamb.token_dealer.settings import SettingsError
    config = organization.get('config') or {}
    try:
        view = settings_view(config, role == 'system_admin')
    except SettingsError as exc:
        raise HTTPException(500, f'Stored LLM access settings are invalid: {exc}') from None
    models, status = _token_dealer_proxy_models(config)
    return {'settings': view, 'proxy_status': status, 'proxy_models': models,
            'organization': {'slug': organization.get('slug'), 'name': organization.get('name')}}


@router.get('/org-admin/settings/token-dealer', dependencies=[Depends(security)])
async def get_token_dealer_settings(request: Request, org: Optional[str] = None):
    admin = await _agent_settings_admin(request, org)
    return _token_dealer_response(admin['organization'], admin.get('role'))


@router.put('/org-admin/settings/token-dealer', dependencies=[Depends(security)])
async def update_token_dealer_settings(request: Request, org: Optional[str] = None):
    from lamb.token_dealer.admin import apply_update, preserve_slot_length
    from lamb.token_dealer.settings import SettingsError
    admin = await _agent_settings_admin(request, org)
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, 'Invalid JSON') from None
    connection = db_manager.get_connection()
    if connection is None:
        raise HTTPException(503, 'Organization settings storage is unavailable')
    try:
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute(f'SELECT config FROM {db_manager.table_prefix}organizations WHERE id=? AND status=?',
                                     (admin['organization_id'], 'active')).fetchone()
            if row is None:
                raise HTTPException(404, 'Organization not found')
            config = json.loads(row[0]) if row[0] else {}
            try:
                previous = config
                config = apply_update(config, body, admin.get('role') == 'system_admin')
                preserve_slot_length(connection, db_manager.table_prefix, admin['organization_id'], previous, config)
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from None
            except SettingsError as exc:
                raise HTTPException(400, str(exc)) from None
            connection.execute(f'UPDATE {db_manager.table_prefix}organizations SET config=?, updated_at=? WHERE id=?',
                               (json.dumps(config), int(time.time()), admin['organization_id']))
    finally:
        connection.close()
    organization = db_manager.get_organization_by_id(admin['organization_id'])
    return _token_dealer_response(organization, admin.get('role'))


@router.get('/org-admin/token-dealer/usage', dependencies=[Depends(security)])
async def get_token_dealer_usage(request: Request, org: Optional[str] = None):
    from lamb.token_dealer import wiring
    from fastapi.concurrency import run_in_threadpool
    from lamb.token_dealer.reporting import usage_report
    from lamb.token_dealer.settings import from_org_config, SettingsError
    admin = await _agent_settings_admin(request, org)
    try:
        settings = from_org_config(admin['organization'].get('config') or {})
    except SettingsError as exc:
        raise HTTPException(500, f'Stored LLM access settings are invalid: {exc}') from None
    return await run_in_threadpool(
        lambda: usage_report(wiring.service(), wiring.ledger(), admin['organization_id'], settings))
