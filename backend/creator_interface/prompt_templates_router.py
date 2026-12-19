"""
Prompt Templates Router for LAMB Creator Interface

This module handles CRUD operations for prompt templates, including:
- Creating, updating, and deleting templates
- Listing user's own templates and shared organization templates
- Duplicating templates
- Exporting templates as JSON
- Toggling sharing status
"""

from fastapi import APIRouter, Request, HTTPException, Depends
from fastapi.security import HTTPBearer
from typing import Optional, List, Dict, Any, Literal, Union
from creator_interface.list_page import ListPage
from lamb.list_query import page_data
import time
from pydantic import BaseModel, Field
from lamb.database_manager import LambDatabaseManager
from lamb.auth_context import allows_organization_shares, AuthContext, get_auth_context
from lamb.logging_config import get_logger

# Configure logging
logger = get_logger(__name__, component="API")

# Initialize router
router = APIRouter(tags=["Prompt Templates"])

# Security
security = HTTPBearer()

# ========== Pydantic Models ==========

class PromptTemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=1000)
    system_prompt: Optional[str] = None
    prompt_template: Optional[str] = None
    is_shared: bool = Field(default=False)
    metadata: Optional[Dict[str, Any]] = Field(default_factory=dict)

class PromptTemplateUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=1000)
    system_prompt: Optional[str] = None
    prompt_template: Optional[str] = None
    is_shared: Optional[bool] = None
    metadata: Optional[Dict[str, Any]] = None

class PromptTemplateResponse(BaseModel):
    id: int
    organization_id: int
    owner_email: str
    name: str
    description: Optional[str]
    system_prompt: Optional[str]
    prompt_template: Optional[str]
    is_shared: bool
    metadata: Dict[str, Any]
    created_at: int
    updated_at: int
    owner_name: Optional[str]
    is_owner: bool

class PromptTemplateListResponse(BaseModel):
    templates: List[PromptTemplateResponse]
    total: int
    page: int
    limit: int

class PromptTemplateDuplicate(BaseModel):
    new_name: Optional[str] = None

class PromptTemplateShareToggle(BaseModel):
    is_shared: bool

class PromptTemplateExportRequest(BaseModel):
    template_ids: List[int]

class PromptTemplateExportResponse(BaseModel):
    export_version: str = "1.0"
    exported_at: str
    templates: List[Dict[str, Any]]

# ========== Helper Functions ==========

def get_user_organization(creator_user: Dict[str, Any]) -> Dict[str, Any]:
    """Get organization for a creator user"""
    db_manager = LambDatabaseManager()
    
    # Get user's organization
    if creator_user.get('organization_id'):
        org = db_manager.get_organization_by_id(creator_user['organization_id'])
        if org:
            return org
    
    # Fallback to system organization
    return db_manager.get_organization_by_slug("lamb")

# ========== Endpoints ==========

class TemplateListQuery(BaseModel):
    # Existing pickers ask for up to 1000 templates.
    limit: int = Field(50, ge=1, le=1000)
    offset: int = Field(0, ge=0, lt=2**63)
    search: Optional[str] = Field(None, max_length=256)
    is_shared: Optional[bool] = None
    sort_by: Literal["name", "created_at", "updated_at"] = "updated_at"
    sort_order: Literal["asc", "desc"] = "desc"
    page_info: bool = False


TemplateList = Union[PromptTemplateListResponse, ListPage[PromptTemplateResponse]]


def _list_templates(auth: AuthContext, query: TemplateListQuery, *, shared_view: bool):
    organization = auth.organization or get_user_organization(auth.user)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")
    db = LambDatabaseManager()
    options = query.model_dump(exclude={"page_info"})
    if shared_view and not allows_organization_shares(auth):
        templates, total = [], 0
    elif shared_view:
        templates, total = db.get_organization_shared_templates(organization["id"], auth.user["email"], **options)
    else:
        templates, total = db.get_user_prompt_templates(auth.user["email"], organization["id"], **options)
    if query.page_info:
        return page_data(templates, total, query.limit, query.offset,
                         {"search": query.search, "is_shared": query.is_shared}, query.sort_by, query.sort_order)
    return PromptTemplateListResponse(templates=templates, total=total,
                                      page=query.offset // query.limit + 1, limit=query.limit)


@router.get("/list", response_model=TemplateList)
def list_user_templates(query: TemplateListQuery = Depends(), auth: AuthContext = Depends(get_auth_context)):
    """Search my templates in this organization by name, description, system prompt or template text."""
    return _list_templates(auth, query, shared_view=False)


@router.get("/shared", response_model=TemplateList)
def list_shared_templates(query: TemplateListQuery = Depends(), auth: AuthContext = Depends(get_auth_context)):
    """Search other Creators' shared templates in this organization. Filters can only narrow that set."""
    return _list_templates(auth, query, shared_view=True)


@router.get("/{template_id}", response_model=PromptTemplateResponse)
async def get_template(
    template_id: int,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Get a specific prompt template by ID.
    
    Args:
        template_id: Template ID
    
    Returns:
        Template details
    """
    try:
        creator_user = auth.user
        
        # Get template from database
        db_manager = LambDatabaseManager()
        template = db_manager.get_prompt_template_by_id(
            template_id=template_id,
            requester_email=creator_user['email']
        )
        
        if not template:
            raise HTTPException(status_code=404, detail="Template not found")
        
        # Check access permissions (must be owner or template must be shared in same org)
        organization = auth.organization if auth.organization else get_user_organization(creator_user)
        if template['owner_email'] != creator_user['email']:
            # Not the owner, check if it's shared in same org
            if (not allows_organization_shares(auth) or not template['is_shared']
                    or template['organization_id'] != organization['id']):
                raise HTTPException(status_code=403, detail="Access denied")
        
        return PromptTemplateResponse(**template)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting template {template_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error getting template: {str(e)}")

@router.post("/create", response_model=PromptTemplateResponse, status_code=201)
async def create_template(
    template_data: PromptTemplateCreate,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Create a new prompt template.
    
    Args:
        template_data: Template creation data
    
    Returns:
        Created template
    """
    try:
        creator_user = auth.user
        
        # Get user's organization
        organization = auth.organization if auth.organization else get_user_organization(creator_user)
        if not organization:
            raise HTTPException(status_code=404, detail="Organization not found")
        
        if getattr(auth, "team", None) and template_data.is_shared:
            from .team_access import require_share_permission
            require_share_permission(LambDatabaseManager(), auth)

        # Create template
        db_manager = LambDatabaseManager()
        template_dict = template_data.model_dump()
        template_dict['organization_id'] = organization['id']
        template_dict['owner_email'] = creator_user['email']
        
        template_id = db_manager.create_prompt_template(template_dict)
        
        if not template_id:
            raise HTTPException(status_code=400, detail="Failed to create template. Name may already exist.")
        
        from lamb.teams.workspace import created
        created(auth, template_id)
        # Get created template
        template = db_manager.get_prompt_template_by_id(
            template_id=template_id,
            requester_email=creator_user['email']
        )
        
        return PromptTemplateResponse(**template)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating template: {e}")
        raise HTTPException(status_code=500, detail=f"Error creating template: {str(e)}")

@router.put("/{template_id}", response_model=PromptTemplateResponse)
async def update_template(
    template_id: int,
    template_data: PromptTemplateUpdate,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Update a prompt template (only owner can update).
    
    Args:
        template_id: Template ID
        template_data: Fields to update
    
    Returns:
        Updated template
    """
    try:
        creator_user = auth.user
        
        # Get existing template to verify ownership
        db_manager = LambDatabaseManager()
        existing = db_manager.get_prompt_template_by_id(
            template_id=template_id,
            requester_email=creator_user['email']
        )
        
        if not existing:
            raise HTTPException(status_code=404, detail="Template not found")
        
        if existing['owner_email'] != creator_user['email']:
            raise HTTPException(status_code=403, detail="Only the owner can update this template")
        
        # Update template
        updates = {k: v for k, v in template_data.model_dump(exclude_unset=True).items() if v is not None}
        
        if (getattr(auth, "team", None) and "is_shared" in updates
                and bool(existing["is_shared"]) != updates["is_shared"]):
            from .team_access import require_share_permission
            require_share_permission(db_manager, auth)
        if not updates:
            raise HTTPException(status_code=400, detail="No fields to update")
        
        success = db_manager.update_prompt_template(
            template_id=template_id,
            updates=updates,
            owner_email=creator_user['email']
        )
        
        if not success:
            raise HTTPException(status_code=400, detail="Failed to update template")
        
        # Get updated template
        template = db_manager.get_prompt_template_by_id(
            template_id=template_id,
            requester_email=creator_user['email']
        )
        
        return PromptTemplateResponse(**template)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating template {template_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error updating template: {str(e)}")

@router.delete("/{template_id}", status_code=204)
async def delete_template(
    template_id: int,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Delete a prompt template (only owner can delete).
    
    Args:
        template_id: Template ID
    
    Returns:
        No content on success
    """
    try:
        creator_user = auth.user
        
        # Delete template (database manager checks ownership)
        db_manager = LambDatabaseManager()
        success = db_manager.delete_prompt_template(
            template_id=template_id,
            owner_email=creator_user['email']
        )
        
        if not success:
            raise HTTPException(status_code=404, detail="Template not found or not authorized")
        
        return None
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting template {template_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error deleting template: {str(e)}")

@router.post("/{template_id}/duplicate", response_model=PromptTemplateResponse, status_code=201)
async def duplicate_template(
    template_id: int,
    duplicate_data: PromptTemplateDuplicate,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Duplicate a prompt template (create a copy for current user).
    
    Args:
        template_id: Template ID to duplicate
        duplicate_data: Optional new name
    
    Returns:
        New template
    """
    try:
        creator_user = auth.user
        
        # Get user's organization
        organization = auth.organization if auth.organization else get_user_organization(creator_user)
        if not organization:
            raise HTTPException(status_code=404, detail="Organization not found")
        
        # Verify user can access the template
        db_manager = LambDatabaseManager()
        original = db_manager.get_prompt_template_by_id(
            template_id=template_id,
            requester_email=creator_user['email']
        )
        
        if not original:
            raise HTTPException(status_code=404, detail="Template not found")
        
        # Check access (must be owner or shared in same org)
        if original['owner_email'] != creator_user['email']:
            if (not allows_organization_shares(auth) or not original['is_shared']
                    or original['organization_id'] != organization['id']):
                raise HTTPException(status_code=403, detail="Access denied")
        
        # Duplicate template
        new_id = db_manager.duplicate_prompt_template(
            template_id=template_id,
            new_owner_email=creator_user['email'],
            new_organization_id=organization['id'],
            new_name=duplicate_data.new_name
        )
        
        if not new_id:
            raise HTTPException(status_code=400, detail="Failed to duplicate template")
        
        from lamb.teams.workspace import created
        created(auth, new_id)
        # Get new template
        template = db_manager.get_prompt_template_by_id(
            template_id=new_id,
            requester_email=creator_user['email']
        )
        
        return PromptTemplateResponse(**template)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error duplicating template {template_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error duplicating template: {str(e)}")

@router.put("/{template_id}/share", response_model=PromptTemplateResponse)
async def toggle_template_sharing(
    template_id: int,
    share_data: PromptTemplateShareToggle,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Toggle sharing status of a template (only owner can change).
    
    Args:
        template_id: Template ID
        share_data: New sharing status
    
    Returns:
        Updated template
    """
    try:
        creator_user = auth.user
        
        # Check if sharing is enabled for the user's organization (only when sharing, not unsharing)
        if share_data.is_shared:
            sharing_enabled = auth.features.get('sharing_enabled', True)
            if not sharing_enabled:
                raise HTTPException(
                    status_code=403,
                    detail="Sharing is not enabled for your organization"
                )
        
        # Toggle sharing
        db_manager = LambDatabaseManager()
        success = db_manager.toggle_template_sharing(
            template_id=template_id,
            owner_email=creator_user['email'],
            is_shared=share_data.is_shared
        )
        
        if not success:
            raise HTTPException(status_code=404, detail="Template not found or not authorized")
        
        # Get updated template
        template = db_manager.get_prompt_template_by_id(
            template_id=template_id,
            requester_email=creator_user['email']
        )
        
        return PromptTemplateResponse(**template)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error toggling sharing for template {template_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error toggling sharing: {str(e)}")

@router.post("/export", response_model=PromptTemplateExportResponse)
async def export_templates(
    export_request: PromptTemplateExportRequest,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Export prompt templates as JSON.
    
    Args:
        export_request: List of template IDs to export
    
    Returns:
        JSON export data
    """
    try:
        creator_user = auth.user
        
        # Get user's organization for access control
        organization = auth.organization if auth.organization else get_user_organization(creator_user)
        if not organization:
            raise HTTPException(status_code=404, detail="Organization not found")
        
        # Get templates
        db_manager = LambDatabaseManager()
        exported_templates = []
        
        for template_id in export_request.template_ids:
            template = db_manager.get_prompt_template_by_id(
                template_id=template_id,
                requester_email=creator_user['email']
            )
            
            if template:
                # Check access
                if template['owner_email'] == creator_user['email'] or \
                   (allows_organization_shares(auth) and template['is_shared']
                    and template['organization_id'] == organization['id']):
                    # Export only relevant fields
                    exported_templates.append({
                        "name": template['name'],
                        "description": template['description'],
                        "system_prompt": template['system_prompt'],
                        "prompt_template": template['prompt_template'],
                        "metadata": template['metadata']
                    })
        
        if not exported_templates:
            raise HTTPException(status_code=404, detail="No templates found to export")
        
        return PromptTemplateExportResponse(
            export_version="1.0",
            exported_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            templates=exported_templates
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error exporting templates: {e}")
        raise HTTPException(status_code=500, detail=f"Error exporting templates: {str(e)}")

