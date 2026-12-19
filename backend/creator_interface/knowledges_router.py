from fastapi import APIRouter, Request, HTTPException, UploadFile, File, Depends, Form, Query
from fastapi.security import HTTPBearer
import os
from dotenv import load_dotenv
from lamb.database_manager import LambDatabaseManager
from typing import Optional, List, Dict, Any, Union, Literal
from pydantic import BaseModel, Field
from lamb.auth_context import allows_organization_shares, _build_auth_context, AuthContext, get_auth_context, workspace_context
from .kb_pages import owned_page
from .kb_file_edits import Citation, UpdatedCitation, RebuildFile, RebuiltFile, update_file
from .list_page import ListPage
from lamb.logging_config import get_logger
from .knowledgebase_classes import (
    KnowledgeBaseCreate, KnowledgeBaseUpdate,
    KnowledgeBaseQuery, KnowledgeBaseListResponse
)
from .kb_server_manager import KBServerManager

# --- Pydantic Models for Knowledges Router --- #

class KnowledgeBaseServerOfflineResponse(BaseModel):
    # Important: forbid extra keys so this model doesn't accidentally match
    # successful responses in Union[...] response_model validation.
    model_config = {"extra": "forbid"}
    status: str = "error"
    message: str = "Knowledge Base server offline"
    kb_server_available: bool = False

class KnowledgeBaseCreateResponse(BaseModel):
    # Assuming the response from kb_server_manager.create_knowledge_base
    # Adjust fields based on actual implementation
    kb_id: str
    name: str
    status: str = "success"
    message: str = "Knowledge base created successfully"

class KnowledgeBaseDetailsResponse(BaseModel):
    # Response from kb_server_manager.get_knowledge_base_details enhanced with LAMB metadata
    id: str
    name: str
    description: Optional[str]
    files: Optional[List[Dict]] = [] # Or use a more specific File model if defined
    # LAMB-specific metadata fields
    is_owner: Optional[bool] = None
    can_modify: Optional[bool] = None
    is_shared: Optional[bool] = None
    shared_by: Optional[str] = None

class KnowledgeBaseUpdateResponse(BaseModel):
    # Assuming the response from kb_server_manager.update_knowledge_base
    kb_id: str
    status: str = "success"
    message: str = "Knowledge base updated successfully"

class KnowledgeBaseDeleteResponse(BaseModel):
    # Assuming the response from kb_server_manager.delete_knowledge_base
    kb_id: str
    status: str = "success"
    message: str = "Knowledge base deleted successfully"
    deleted_embeddings: Optional[int] = None
    removed_files: Optional[List[Any]] = None
    collection_name: Optional[str] = None

# Define the structure for a single query result item
class QueryResultItem(BaseModel):
    similarity: Optional[float] = None
    data: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = {}

class KnowledgeBaseQueryResponse(BaseModel):
    # Assuming the response from kb_server_manager.query_knowledge_base
    # Define based on the actual structure returned by the KB server query
    results: List[QueryResultItem] # Use the specific item model
    status: str = "success"
    # Add other fields if the manager returns them (like kb_id, query, debug_info)
    kb_id: Optional[str] = None
    query: Optional[str] = None
    debug_info: Optional[Dict[str, Any]] = None

class FileUploadItemResponse(BaseModel):
    id: Optional[str] = None
    filename: str
    size: Optional[int] = None
    content_type: Optional[str] = None
    status: str = "success"
    message: Optional[str] = None
    file_id: Optional[str] = None

class FileUploadKBResponse(BaseModel):
    uploaded_files: List[FileUploadItemResponse]
    message: Optional[str] = None
    knowledge_base_id: Optional[str] = None
    status: str = "success"

class DeleteFileKBResponse(BaseModel):
    # Assuming response from kb_server_manager.delete_file_from_kb
    kb_id: str
    file_id: str
    status: str = "success"
    message: str = "File deleted successfully"

class IngestionPluginParam(BaseModel):
    name: str
    type: str
    required: bool
    default: Optional[Any] = None
    description: Optional[str] = None

# --- Updated Pydantic Models for Ingestion Plugins ---

# Define the inner structure for a parameter description based on logged data
class IngestionParameterDetail(BaseModel):
    type: str
    description: Optional[str] = None
    default: Optional[Any] = None
    required: bool = False
    enum: Optional[List[str]] = None  # Allowed values for select/dropdown
    enum_labels: Optional[Dict[str, str]] = None  # Human-readable labels for enum values
    visible_when: Optional[Dict[str, List[str]]] = None  # Conditional visibility based on other param values
    help_text: Optional[str] = None  # Additional help/guidance text
    min: Optional[float] = None  # Minimum value for numeric inputs
    max: Optional[float] = None  # Maximum value for numeric inputs
    ui_hint: Optional[str] = None  # Hint for UI rendering (e.g., "slider", "select", "number")
    applicable_to: Optional[List[str]] = None  # File types this parameter applies to

# Update IngestionPlugin to use the correct key 'parameters' and its Dict structure
class IngestionPlugin(BaseModel):
    name: str
    description: str
    kind: str
    supported_file_types: Optional[List[str]] = [] # Add field based on logged data
    parameters: Dict[str, IngestionParameterDetail] = {} # Use correct key and type

class GetIngestionPluginsResponse(BaseModel):
    plugins: List[IngestionPlugin] # Relies on the updated IngestionPlugin model

# --- End Updated Ingestion Plugin Models ---

class PluginIngestFileResponse(BaseModel):
    status: str
    file_registry_id: Optional[int] = None
    collection_id: Optional[str] = None
    file: Optional[Dict[str, Any]] = None
    message: Optional[str] = None
    document_count: Optional[int] = None

class KBShareToggle(BaseModel):
    """Request model for toggling KB sharing"""
    is_shared: bool = Field(..., description="New sharing status")

class KBShareToggleResponse(BaseModel):
    """Response model for KB sharing toggle"""
    kb_id: str
    is_shared: bool
    message: str

class BasePluginIngestRequest(BaseModel):
    """Request body for plugin base ingestion (no direct file upload from client).

    The frontend sends JSON with the plugin name and arbitrary parameters.
    We create a synthetic in-memory file so we can re-use the existing file
    ingestion pipeline (KB server currently only exposes ingest-file).
    """
    plugin_name: str = Field(..., description="Name of the ingestion plugin to run")
    parameters: Dict[str, Any] = Field(default_factory=dict, description="Plugin parameters")

class ErrorResponseDetail(BaseModel):
    detail: Union[str, Dict[str, Any]]


# --- Ingestion Status API Models --- #

class IngestionProgress(BaseModel):
    """Progress information for an ingestion job"""
    current: int = 0
    total: int = 0
    percentage: float = 0.0
    message: Optional[str] = ""

class IngestionJobResponse(BaseModel):
    """Response model for a single ingestion job"""
    id: int
    job_id: int  # Alias for id
    collection_id: int
    collection_name: Optional[str] = None
    original_filename: str
    file_path: Optional[str] = None
    file_url: Optional[str] = None
    file_size: Optional[int] = 0
    content_type: Optional[str] = None
    plugin_name: str
    plugin_params: Optional[Dict[str, Any]] = {}
    status: str  # pending, processing, completed, failed, cancelled, deleted
    document_count: int = 0
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    processing_started_at: Optional[str] = None
    processing_completed_at: Optional[str] = None
    processing_duration_seconds: Optional[float] = None
    progress: Optional[IngestionProgress] = None
    error_message: Optional[str] = None
    error_details: Optional[Dict[str, Any]] = None
    processing_stats: Optional[Dict[str, Any]] = None  # Detailed processing statistics (Jan 2026)
    owner: Optional[str] = None

class IngestionJobListResponse(BaseModel):
    """Response model for listing ingestion jobs"""
    total: int
    items: List[IngestionJobResponse]
    limit: int = 50
    offset: int = 0
    has_more: bool = False

class IngestionStatusSummary(BaseModel):
    """Summary of ingestion job statuses for a collection"""
    collection_id: int
    collection_name: Optional[str] = None
    total_jobs: int = 0
    by_status: Dict[str, int] = {}
    currently_processing: int = 0
    recent_failures: List[Dict[str, Any]] = []
    oldest_processing_job: Optional[Dict[str, Any]] = None

class RetryJobRequest(BaseModel):
    """Request model for retrying a failed job"""
    override_params: Optional[Dict[str, Any]] = None

# --- End Ingestion Status API Models --- #

# --- End Pydantic Models --- #

# Set up logger for knowledges router
logger = get_logger(__name__, component="API")

# Load environment variables
load_dotenv()

# Import config module
import config

# Get environment variables
LAMB_HOST = config.LAMB_WEB_HOST
# Note: LAMB_BEARER_TOKEN is configured in config.py
LAMB_KB_SERVER = os.getenv('LAMB_KB_SERVER', None)
LAMB_KB_SERVER_TOKEN = os.getenv('LAMB_KB_SERVER_TOKEN')
if not LAMB_KB_SERVER_TOKEN:
    raise ValueError("LAMB_KB_SERVER_TOKEN environment variable is required")

# Check if KB server is configured
KB_SERVER_CONFIGURED = LAMB_KB_SERVER is not None and LAMB_KB_SERVER.strip() != ''

router = APIRouter()
security = HTTPBearer()

db_manager = LambDatabaseManager()
kb_server_manager = KBServerManager()


# Helper function to authenticate creator user
async def authenticate_creator_user(request: Request) -> Dict[str, Any]:
    """
    Authenticate a creator user from the request's Authorization header.
    Uses AuthContext internally for centralized auth resolution.
    
    Args:
        request: FastAPI request object
    
    Returns:
        Dict with creator user information
    
    Raises:
        HTTPException: If authentication fails
    """
    auth_header = request.headers.get("Authorization")
    logger.info(f"Auth header present: {auth_header is not None}")
    
    if not auth_header:
        raise HTTPException(
            status_code=401,
            detail="Authorization header required"
        )
    
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else auth_header
    
    try:
        auth_ctx = workspace_context(request, token) or _build_auth_context(token)
    except Exception as auth_err:
        logger.error(f"Exception during authentication: {str(auth_err)}")
        raise HTTPException(
            status_code=401,
            detail=f"Authentication error: {str(auth_err)}"
        )
        
    if not auth_ctx:
        logger.error("Failed to get creator user from token")
        raise HTTPException(
            status_code=401,
            detail="Invalid authentication or user not found in creator database"
        )
    
    creator_user = auth_ctx.user
    logger.info(f"Creator user authenticated: {creator_user.get('email')}")
    return creator_user


def team_storage(request: Request, access_control: Optional[str]):
    """Team sharing uses the LAMB registry. The underlying collection stays private."""
    if getattr(request.state, "team_auth", None) is not None and access_control not in (None, "private"):
        raise HTTPException(403, "Use Team sharing to grant access to this knowledge base")


def get_user_organization(creator_user: Dict[str, Any]) -> Dict[str, Any]:
    """
    Get organization for a creator user.
    
    Args:
        creator_user: Dict containing creator user information
    
    Returns:
        Dict with organization information
    """
    db_manager = LambDatabaseManager()
    
    # Get user's organization
    if creator_user.get('organization_id'):
        org = db_manager.get_organization_by_id(creator_user['organization_id'])
        if org:
            return org
    
    # Fallback to system organization
    return db_manager.get_organization_by_slug("lamb")


@router.patch("/kb/{kb_id}/files/{file_id}/metadata", response_model=UpdatedCitation, tags=["Knowledge Base Management"])
async def edit_file_citation(kb_id: int, file_id: int, body: Citation, auth: AuthContext = Depends(get_auth_context)):
    """Correct or clear the citation of an uploaded file without regenerating vectors."""
    return await update_file(kb_server_manager, auth, kb_id, file_id, body)


@router.post("/kb/{kb_id}/files/{file_id}/rebuild", response_model=RebuiltFile, tags=["Knowledge Base Management"])
async def rebuild_file(kb_id: int, file_id: int, body: RebuildFile, auth: AuthContext = Depends(get_auth_context)):
    """Rebuild only a retained source in a collection the caller owns."""
    return await update_file(kb_server_manager, auth, kb_id, file_id, body)


@router.get("/list", response_model=ListPage[dict], tags=["Knowledge Base Management"])
async def list_owned_knowledge_bases(
    limit: int = Query(10, ge=1, le=100),
    offset: int = Query(0, ge=0, lt=2**63),
    search: Optional[str] = Query(None, max_length=256),
    sort_by: Literal["name", "created_at", "document_count"] = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    auth: AuthContext = Depends(get_auth_context),
):
    """Search owned collections by name or description. The KB server applies the entire query."""
    return await owned_page(kb_server_manager, auth.user, limit, offset, search, sort_by, sort_order)


@router.get(
    "/user",
    response_model=Union[KnowledgeBaseListResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "kb-server-connection"],
    summary="Get User's Owned Knowledge Bases",
    description="""Get all knowledge bases owned by the authenticated user.
    Includes auto-registration of missing KBs and lazy cleanup of stale entries.
    Returns only KBs owned by the user (not shared ones).
    
    If the KB server is unavailable, returns a status message instead of throwing an error.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/knowledgebases/user' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "knowledge_bases": [
    {
      "id": "kb_uuid_1",
      "name": "My KB",
      "description": "My knowledge base",
      "is_owner": true,
      "is_shared": false,
      "can_modify": true
    }
  ]
}
```

Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Knowledge bases retrieved successfully or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X GET 'http://localhost:8000/creator/knowledgebases/user' \\
-H 'Authorization: Bearer <user_token>'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def get_user_knowledge_bases(request: Request):
    """
    Get user's OWNED knowledge bases only.
    If the KB server is unavailable, returns a status message instead of throwing an error.
    """
    logger.info("Retrieving user's owned knowledge bases from KB server")
    try:
        # Authenticate creator user first to get organization context
        creator_user = await authenticate_creator_user(request)
        
        # Check if KB server is available (using user's organization config)
        kb_available = await kb_server_manager.is_kb_server_available(creator_user)
        if not kb_available:
            logger.warning("Knowledge Base server is offline or not configured")
            return {
                "status": "error",
                "message": "Knowledge Base server offline",
                "kb_server_available": False
            }
        
        # Get owned knowledge bases from the KB server
        knowledge_bases = await kb_server_manager.get_user_knowledge_bases(creator_user)
        
        # Return knowledge bases to the client
        logger.info(f"Returning {len(knowledge_bases)} owned knowledge bases to client")
        return {"knowledge_bases": knowledge_bases}

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error retrieving user's knowledge bases: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/shared",
    response_model=Union[KnowledgeBaseListResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "kb-server-connection"],
    summary="Get Organization Shared Knowledge Bases",
    description="""Get all knowledge bases shared in the user's organization (excluding user's own).
    Includes lazy cleanup of stale entries.
    Returns only KBs shared by other users in the organization.
    
    If the KB server is unavailable, returns a status message instead of throwing an error.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/knowledgebases/shared' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "knowledge_bases": [
    {
      "id": "kb_uuid_2",
      "name": "Shared KB",
      "description": "Shared knowledge base",
      "is_owner": false,
      "is_shared": true,
      "can_modify": false,
      "shared_by": "John Doe"
    }
  ]
}
```

Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Shared knowledge bases retrieved successfully or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X GET 'http://localhost:8000/creator/knowledgebases/shared' \\
-H 'Authorization: Bearer <user_token>'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def get_shared_knowledge_bases(request: Request):
    """
    Get organization shared knowledge bases (excluding user's own).
    If the KB server is unavailable, returns a status message instead of throwing an error.
    """
    logger.info("Retrieving shared knowledge bases from KB server")
    try:
        # Authenticate creator user first to get organization context
        creator_user = await authenticate_creator_user(request)
        if not allows_organization_shares(getattr(request.state, "team_auth", None)):
            return {"knowledge_bases": []}
        
        # Check if KB server is available (using user's organization config)
        kb_available = await kb_server_manager.is_kb_server_available(creator_user)
        if not kb_available:
            logger.warning("Knowledge Base server is offline or not configured")
            return {
                "status": "error",
                "message": "Knowledge Base server offline",
                "kb_server_available": False
            }
        
        # Get shared knowledge bases from the KB server
        knowledge_bases = await kb_server_manager.get_org_shared_knowledge_bases(creator_user)
        
        # Return knowledge bases to the client
        logger.info(f"Returning {len(knowledge_bases)} shared knowledge bases to client")
        return {"knowledge_bases": knowledge_bases}

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error retrieving shared knowledge bases: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "",
    response_model=Union[KnowledgeBaseCreateResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "kb-server-connection"],
    summary="Create Knowledge Base",
    description="""Create a new knowledge base by connecting to the configured KB server.
    Requires KB server to be available.

Example Request Body:
```json
{
  "name": "New Research KB",
  "description": "Knowledge base for ongoing research project.",
  "access_control": "private"
}
```

Example Success Response:
```json
{
  "kb_id": "kb_uuid_new",
  "name": "New Research KB",
  "status": "success",
  "message": "Knowledge base created successfully"
}
```
Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
Example Error Response (KB Server Failure):
```json
{
  "detail": "Failed to create knowledge base on KB server: {'detail': 'Collection name already exists'}"
}
```
    """,
    dependencies=[Depends(security)],
    openapi_extra={
        "requestBody": {
            "content": {
                "application/json": {
                    "schema": KnowledgeBaseCreate.schema()
                }
            }
        },
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X POST 'http://localhost:8000/creator/knowledgebases' \\
-H 'Authorization: Bearer <user_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "name": "New Research KB",
  "description": "Knowledge base for ongoing research project.",
  "access_control": "private"
}'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def create_knowledge_base(
    kb_data: KnowledgeBaseCreate,
    request: Request
):
    """
    Create a new knowledge base by connecting to the KB server
    """
    logger.info("Creating knowledge base via KB server")
    team_storage(request, kb_data.access_control)
    try:
        # Authenticate creator user first to get organization context
        creator_user = await authenticate_creator_user(request)
        
        # Check if KB server is available (using user's organization config)
        kb_available = await kb_server_manager.is_kb_server_available(creator_user)
        if not kb_available:
            logger.warning("Knowledge Base server is offline or not configured")
            return {
                "status": "error",
                "message": "Knowledge Base server offline",
                "kb_server_available": False
            }
        
        # Create the knowledge base using the KB server manager
        result = await kb_server_manager.create_knowledge_base(
            kb_data=kb_data,
            creator_user=creator_user
        )
        logger.info(f"Knowledge base creation result: {result}")
        
        # Check if the result message indicates success regardless of status field
        if result and isinstance(result, dict):
            from lamb.teams.workspace import created
            created(getattr(request.state, "team_auth", None), result.get("kb_id"))
            if "message" in result and "Knowledge base created successfully" in result.get("message", ""):
                # Fix the response to match KnowledgeBaseCreateResponse model
                # Ensure kb_id and name are included
                return {
                    "kb_id": str(result.get("kb_id", "")),
                    "name": result.get("name", kb_data.name),
                    "status": "success",
                    "message": result.get("message", "Knowledge base created successfully")
                }
        
        # Return original result if no fixing needed
        return result
                
    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error creating knowledge base: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error creating knowledge base: {str(e)}"
        )


@router.get(
    "/kb/{kb_id}",
    response_model=Union[KnowledgeBaseDetailsResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "kb-server-connection"],
    summary="Get Knowledge Base Details",
    description="""Get details of a specific knowledge base, including its files, by connecting to the KB server.
    Requires KB server to be available.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_1' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "id": "kb_uuid_1",
  "name": "CS101 Readings",
  "description": "Required readings for the course.",
  "files": [
    {
       "id": "file_abc",
       "filename": "chapter1.pdf"
       # ... other file details from KB server ...
    }
  ]
}
```

Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
Example Error Response (Not Found):
```json
{
  "detail": "Knowledge base kb_uuid_nonexistent not found on KB server"
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Successfully retrieved knowledge base details or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "Knowledge Base not found"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X GET 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_1' \\
-H 'Authorization: Bearer <user_token>'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def get_knowledge_base(kb_id: str, request: Request):
    """
    Get details of a specific knowledge base by connecting to the KB server.
    If the KB server is unavailable, returns a status message instead of throwing an error.
    """
    logger.info(f"Getting knowledge base details for ID: {kb_id} from KB server")
    try:
        # Authenticate creator user first to get organization context
        creator_user = await authenticate_creator_user(request)
        
        # Check if KB server is available (using user's organization config)
        kb_available = await kb_server_manager.is_kb_server_available(creator_user)
        if not kb_available:
            logger.warning("Knowledge Base server is offline or not configured")
            return {
                "status": "error",
                "message": "Knowledge Base server offline",
                "kb_server_available": False
            }
        db_manager = LambDatabaseManager()
        
        # Check access (owner OR shared can view)
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        
        if not can_access:
            raise HTTPException(
                status_code=404, 
                detail="Knowledge base not found or not accessible"
            )
        
        logger.info(f"User {creator_user['id']} accessing KB {kb_id} with access type: {access_type}")

        # Get knowledge base details from KB server
        # Pass access_type to skip ownership check for shared KBs
        result = await kb_server_manager.get_knowledge_base_details(kb_id, creator_user, access_type=access_type)
        
        # Enhance with LAMB metadata
        if isinstance(result, dict):
            entry = db_manager.get_kb_registry_entry(kb_id)
            # Always set can_modify based on access_type, regardless of entry existence
            result['is_owner'] = (access_type == 'owner')
            result['can_modify'] = (access_type == 'owner')
            if entry:
                result['is_shared'] = entry.get('is_shared', False)
                if access_type == 'shared':
                    result['shared_by'] = entry.get('owner_name') or entry.get('owner_email', 'Unknown')
            else:
                # If no entry, assume not shared
                result['is_shared'] = False
        
        return result

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error getting knowledge base details: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=str(e)
        )


@router.patch(
    "/kb/{kb_id}",
    response_model=Union[KnowledgeBaseUpdateResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "kb-server-connection"],
    summary="Update Knowledge Base",
    description="""Update properties of a knowledge base (name, description, etc.) by connecting to the KB server.
    Requires KB server to be available.

Example Request Body:
```json
{
  "description": "Updated description for the research project KB.",
  "access_control": "public"
}
```

Example Success Response:
```json
{
  "kb_id": "kb_uuid_new",
  "status": "success",
  "message": "Knowledge base updated successfully"
}
```

Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
Example Error Response:
```json
{
  "detail": "Failed to update knowledge base on KB server: {'detail': 'Update error...'}"
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Knowledge base updated successfully or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "Knowledge Base not found"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "requestBody": {
            "content": {
                "application/json": {
                    "schema": KnowledgeBaseUpdate.schema()
                }
            }
        },
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X PATCH 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_new' \\
-H 'Authorization: Bearer <user_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "description": "Updated description for the research project KB.",
  "access_control": "public"
}'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def update_knowledge_base(
    kb_id: str,
    kb_data: KnowledgeBaseUpdate,
    request: Request
):
    """
    Update a knowledge base by connecting to the KB server
    """
    logger.info(f"Updating knowledge base {kb_id} via KB server")
    team_storage(request, kb_data.access_control)
    try:
        # Authenticate creator user first to get organization context
        creator_user = await authenticate_creator_user(request)
        
        # Check if KB server is available (using user's organization config)
        kb_available = await kb_server_manager.is_kb_server_available(creator_user)
        if not kb_available:
            logger.warning("Knowledge Base server is offline or not configured")
            return {
                "status": "error",
                "message": "Knowledge Base server offline",
                "kb_server_available": False
            }
        db_manager = LambDatabaseManager()
        
        # Check access (owner only)
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        
        if not can_access:
            raise HTTPException(status_code=404, detail="KB not found")
        
        if access_type != 'owner':
            raise HTTPException(
                status_code=403,
                detail="Only KB owner can update KB settings"
            )
        
        # Update the knowledge base using the KB server manager
        result = await kb_server_manager.update_knowledge_base(
            kb_id=kb_id,
            kb_data=kb_data,
            creator_user=creator_user
        )
        
        # Update cached name in registry if changed
        if kb_data.name is not None and isinstance(result, dict):
            db_manager.update_kb_registry_name(kb_id, kb_data.name)
        
        return result

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error updating knowledge base: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error updating knowledge base: {str(e)}"
        )


@router.put(
    "/kb/{kb_id}/share",
    response_model=KBShareToggleResponse,
    tags=["Knowledge Base Management"],
    summary="Toggle KB Sharing",
    description="""Toggle knowledge base sharing within organization.
    Only the KB owner can change sharing settings.
    
    Example Request:
```bash
    curl -X PUT 'http://localhost:9099/creator/knowledgebases/kb/kb_uuid_1/share' \\
    -H 'Authorization: Bearer <user_token>' \\
    -H 'Content-Type: application/json' \\
    -d '{"is_shared": true}'
```
    """,
    dependencies=[Depends(security)]
)
async def toggle_kb_sharing(
    kb_id: str,
    share_data: KBShareToggle,
    request: Request
):
    """
    Toggle KB sharing status (exactly like prompt templates).
    Only owner can change sharing settings.
    """
    logger.info(f"Toggling KB {kb_id} sharing to {share_data.is_shared}")
    
    try:
        # Authenticate creator user
        creator_user = await authenticate_creator_user(request)
        db_manager = LambDatabaseManager()
        
        # Get registry entry
        entry = db_manager.get_kb_registry_entry(kb_id)
        if not entry:
            raise HTTPException(
                status_code=404, 
                detail="Knowledge base not found"
            )
        
        # Verify ownership
        if entry['owner_user_id'] != creator_user['id']:
            raise HTTPException(
                status_code=403,
                detail="Only KB owner can change sharing settings"
            )
        
        # Check if sharing is enabled for the user's organization (only when sharing, not unsharing)
        if share_data.is_shared:
            org = get_user_organization(creator_user)
            if org:
                config = org.get('config', {})
                features = config.get('features', {})
                sharing_enabled = features.get('sharing_enabled', True)
                
                if not sharing_enabled:
                    raise HTTPException(
                        status_code=403,
                        detail="Sharing is not enabled for your organization"
                    )
        
        # If trying to unshare, check if KB is used by other users' assistants
        if not share_data.is_shared:
            using_assistants = db_manager.check_kb_used_by_other_users(kb_id, creator_user['id'])
            if using_assistants:
                # Build list of assistant names for error message
                assistant_names = [f"{a['name']} (by {a['owner_name']})" for a in using_assistants]
                assistant_list = ", ".join(assistant_names[:3])  # Show first 3
                if len(using_assistants) > 3:
                    assistant_list += f" and {len(using_assistants) - 3} more"
                
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot unshare KB: It is currently used by {len(using_assistants)} assistant(s): {assistant_list}. Please ask users to remove this KB from their assistants first."
                )
        
        # Toggle sharing
        success = db_manager.toggle_kb_sharing(kb_id, share_data.is_shared)
        
        if not success:
            raise HTTPException(
                status_code=500, 
                detail="Failed to update sharing status"
            )
        
        return {
            "kb_id": kb_id,
            "is_shared": share_data.is_shared,
            "message": f"KB is now {'shared with organization' if share_data.is_shared else 'private'}"
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error toggling KB sharing: {e}")
        raise HTTPException(status_code=500, detail=f"Error toggling sharing: {str(e)}")


@router.delete(
    "/kb/{kb_id}",
    response_model=Union[KnowledgeBaseDeleteResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "kb-server-connection"],
    summary="Delete Knowledge Base",
    description="""Delete a knowledge base and its associated data by connecting to the KB server.
    Requires KB server to be available.

Example Request:
```bash
curl -X DELETE 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_new' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "kb_id": "kb_uuid_new",
  "status": "success",
  "message": "Knowledge base deleted successfully"
}
```

Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
Example Error Response (Not Found):
```json
{
  "detail": "Knowledge base kb_uuid_nonexistent not found on KB server"
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Knowledge base deleted successfully or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "Knowledge Base not found"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X DELETE 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_new' \\
-H 'Authorization: Bearer <user_token>'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def delete_knowledge_base(kb_id: str, request: Request):
    """
    Delete a knowledge base by connecting to the KB server
    """
    logger.info(f"Deleting knowledge base {kb_id} via KB server")
    try:
        # Authenticate creator user first to get organization context
        creator_user = await authenticate_creator_user(request)
        
        # Check if KB server is available (using user's organization config)
        kb_available = await kb_server_manager.is_kb_server_available(creator_user)
        if not kb_available:
            logger.warning("Knowledge Base server is offline or not configured")
            return {
                "status": "error",
                "message": "Knowledge Base server offline",
                "kb_server_available": False
            }
        db_manager = LambDatabaseManager()
        
        # Check access (owner only)
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        
        if not can_access:
            raise HTTPException(status_code=404, detail="KB not found")
        
        if access_type != 'owner':
            raise HTTPException(
                status_code=403,
                detail="Only KB owner can delete KB"
            )
        
        # Delete the knowledge base using the KB server manager
        result = await kb_server_manager.delete_knowledge_base(
            kb_id=kb_id,
            creator_user=creator_user
        )
        
        # Delete from registry
        db_manager.delete_kb_registry_entry(kb_id)
        
        return result

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error deleting knowledge base: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error deleting knowledge base: {str(e)}"
        )


@router.post(
    "/kb/{kb_id}/query",
    response_model=Union[KnowledgeBaseQueryResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "kb-server-connection"],
    summary="Query Knowledge Base",
    description="""Query a specific knowledge base using the configured KB server.
    Requires KB server to be available.

Example Request Body:
```json
{
  "query_text": "What were the main findings?",
  "plugin_name": "simple_query",
  "plugin_params": {
    "top_k": 5,
    "threshold": 0.6
  }
}
```

Example Success Response:
```json
{
  "results": [
    {
      "document_id": "doc1",
      "text": "The main finding was...",
      "score": 0.85
    },
    {
      "document_id": "doc2",
      "text": "Further analysis showed...",
      "score": 0.72
    }
  ],
  "status": "success"
}
```

Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
Example Error Response:
```json
{
  "detail": "Error querying KB server: {'detail': 'Invalid plugin parameters'}"
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Query executed successfully or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "Knowledge Base not found"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "requestBody": {
            "content": {
                "application/json": {
                    "schema": KnowledgeBaseQuery.schema()
                }
            }
        },
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X POST 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_1/query' \\
-H 'Authorization: Bearer <user_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "query_text": "What were the main findings?",
  "plugin_name": "simple_query",
  "plugin_params": {
    "top_k": 5,
    "threshold": 0.6
  }
}'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def query_knowledge_base(
    kb_id: str,
    query_data: KnowledgeBaseQuery,
    request: Request
):
    """
    Query a knowledge base by connecting to the KB server
    """
    logger.info(f"Querying knowledge base {kb_id} via KB server with: {query_data.query_text}")
    try:
        # Authenticate creator user first to get organization context
        creator_user = await authenticate_creator_user(request)
        
        # Check if KB server is available (using user's organization config)
        kb_available = await kb_server_manager.is_kb_server_available(creator_user)
        if not kb_available:
            return {
                "status": "error",
                "message": "Knowledge Base server offline",
                "kb_server_available": False
            }
        db_manager = LambDatabaseManager()
        
        # Check access (owner OR shared can query)
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        
        if not can_access:
            raise HTTPException(
                status_code=404, 
                detail="KB not found or not accessible"
            )
        
        logger.info(f"User {creator_user['id']} querying KB {kb_id} with access type: {access_type}")
        
        # Both owner and shared users can query
        # Pass access_type to skip ownership check for shared KBs
        result = await kb_server_manager.query_knowledge_base(
            kb_id=kb_id,
            query_data=query_data.dict(),
            creator_user=creator_user,
            access_type=access_type
        )
        
        return result

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error querying knowledge base: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error querying knowledge base: {str(e)}"
        )


@router.post(
    "/kb/{kb_id}/files",
    response_model=Union[FileUploadKBResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "kb-server-connection"],
    summary="Upload Files To Knowledge Base",
    description="""Upload one or more files to a specific knowledge base via the KB server.
    Requires multipart/form-data with one or more 'files' parts.
    Requires KB server to be available.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_1/files' \\
-H 'Authorization: Bearer <user_token>' \\
-F 'files=@/path/to/report.pdf' \\
-F 'files=@/path/to/data.csv'
```

Example Success Response:
```json
{
  "uploaded_files": [
    {
      "filename": "report.pdf",
      "status": "success",
      "message": "File uploaded and ingested.",
      "file_id": "file_xyz"
    },
    {
      "filename": "data.csv",
      "status": "success",
      "message": "File uploaded and ingested.",
      "file_id": "file_123"
    }
  ],
  "status": "success"
}
```
Example Response with Errors:
```json
{
  "uploaded_files": [
    {
      "filename": "report.pdf",
      "status": "success",
      "message": "File uploaded and ingested.",
      "file_id": "file_xyz"
    },
    {
      "filename": "unsupported.zip",
      "status": "error",
      "message": "Unsupported file type",
      "file_id": null
    }
  ],
  "status": "partial_success"
}
```
Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Files processed (check individual statuses) or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "Knowledge Base not found"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "requestBody": {
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "files": {
                                "type": "array",
                                "items": {"type": "string", "format": "binary"}
                            }
                        },
                        "required": ["files"]
                    }
                }
            }
        },
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X POST 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_1/files' \\
-H 'Authorization: Bearer <user_token>' \\
-F 'files=@/path/to/report.pdf' \\
-F 'files=@/path/to/data.csv'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def upload_files_to_kb(
    request: Request,
    kb_id: str,
    files: List[UploadFile] = File(...)
):
    """
    Upload files to a knowledge base by connecting to the KB server
    """
    logger.info(f"Uploading files to knowledge base {kb_id} via KB server")
    try:
        # Authenticate creator user first to get organization context
        creator_user = await authenticate_creator_user(request)
        
        # Check if KB server is available (using user's organization config)
        kb_available = await kb_server_manager.is_kb_server_available(creator_user)
        if not kb_available:
            logger.warning("Knowledge Base server is offline or not configured")
            return {
                "status": "error",
                "message": "Knowledge Base server offline",
                "kb_server_available": False
            }
        db_manager = LambDatabaseManager()
        
        # Check access
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        
        if not can_access:
            raise HTTPException(status_code=404, detail="KB not found")
        
        # Only owner can upload
        if access_type != 'owner':
            raise HTTPException(
                status_code=403,
                detail="Only KB owner can upload files. You have read-only access to this shared KB."
            )
        
        # Upload files to the knowledge base using the KB server manager
        result = await kb_server_manager.upload_files_to_kb(
            kb_id=kb_id,
            files=files,
            creator_user=creator_user
        )
        
        return result

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error uploading files to knowledge base: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error uploading files to knowledge base: {str(e)}"
        )


@router.delete(
    "/kb/{kb_id}/files/{file_id}",
    response_model=Union[DeleteFileKBResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "kb-server-connection"],
    summary="Delete File From Knowledge Base",
    description="""Delete a specific file from a knowledge base via the KB server.
    Requires KB server to be available.

Example Request:
```bash
curl -X DELETE 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_1/files/file_xyz' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "kb_id": "kb_uuid_1",
  "file_id": "file_xyz",
  "status": "success",
  "message": "File deleted successfully"
}
```

Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
Example Error Response (Not Found):
```json
{
  "detail": "File file_nonexistent not found in knowledge base kb_uuid_1 on KB server"
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "File deleted successfully or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "Knowledge Base or File not found"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X DELETE 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_1/files/file_xyz' \\
-H 'Authorization: Bearer <user_token>'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def delete_file_from_kb(kb_id: str, file_id: str, request: Request):
    """
    Delete a file from a knowledge base by connecting to the KB server
    """
    logger.info(f"Deleting file {file_id} from knowledge base {kb_id} via KB server")
    try:
        # Authenticate creator user first to get organization context
        creator_user = await authenticate_creator_user(request)
        
        # Check if KB server is available (using user's organization config)
        kb_available = await kb_server_manager.is_kb_server_available(creator_user)
        if not kb_available:
            logger.warning("Knowledge Base server is offline or not configured")
            return {
                "status": "error",
                "message": "Knowledge Base server offline",
                "kb_server_available": False
            }
        db_manager = LambDatabaseManager()
        
        # Check access
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        
        if not can_access:
            raise HTTPException(status_code=404, detail="KB not found")
        
        # Only owner can delete files
        if access_type != 'owner':
            raise HTTPException(
                status_code=403,
                detail="Only KB owner can delete files. You have read-only access to this shared KB."
            )
        
        # Delete the file using the KB server manager
        result = await kb_server_manager.delete_file_from_kb(
            kb_id=kb_id,
            file_id=file_id,
            creator_user=creator_user
        )
        
        return result

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Error deleting file from knowledge base: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error deleting file from knowledge base: {str(e)}"
        )


@router.get(
    "/ingestion-plugins",
    response_model=Union[GetIngestionPluginsResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "Plugins", "kb-server-connection"],
    summary="Get Ingestion Plugins",
    description="""Get a list of available ingestion plugins and their parameters from the KB server.
    Requires KB server to be available.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/knowledgebases/ingestion-plugins' \\
-H 'Authorization: Bearer <user_token>' # May not be needed if KB server doesn't require auth for this
```

Example Success Response:
```json
{
  "plugins": [
    {
      "name": "markitdown_ingest",
      "description": "Ingest various file formats by converting to Markdown...",
      "kind": "file_ingestion",
      "supported_file_types": ["json", "xml", "pdf", ...],
      "parameters": {
        "chunk_size": {
          "type": "integer",
          "description": "Size of each chunk",
          "default": 1000,
          "required": false
        },
        "chunk_overlap": {
          "type": "integer",
          "description": "Number of units to overlap between chunks",
          "default": 200,
          "required": false
        }
        # ... other parameters ...
      }
    },
    {
      "name": "simple_ingest",
      "description": "Ingest text files...",
      "supported_file_types": ["md", "txt", ...],
      "parameters": {
        "chunk_size": {
          "type": "integer",
          "description": "Size of each chunk",
          "default": 1000,
          "required": false
        }
        # ... other parameters ...
      }
    }
    # ... other plugins ...
  ]
}
```
Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
    """,
    dependencies=[Depends(security)], # Added dependency for consistency, adjust if not needed
    responses={
        200: {"description": "Successfully retrieved ingestion plugins or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed (if required)"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X GET 'http://localhost:8000/creator/knowledgebases/ingestion-plugins' \\
-H 'Authorization: Bearer <user_token>' # Include if required by KB server
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def get_ingestion_plugins(request: Request):
    """
    Get a list of available ingestion plugins and their parameters
    """
    logger.info("Getting available ingestion plugins")
    
    try:
        # First check if KB server is available
        if not await kb_server_manager.is_kb_server_available():
            logger.error("KB server is not available")
            raise HTTPException(
                status_code=503,
                detail="KB server is not available"
            )
            
        # Get the plugins
        plugins = await kb_server_manager.get_ingestion_plugins()
        logger.info(f"KB-router: Plugins: {plugins}")
        # Return the plugins wrapped in a dictionary matching the response model
        return {"plugins": plugins}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting ingestion plugins: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error getting ingestion plugins: {str(e)}"
        )

@router.post(
    "/kb/{kb_id}/plugin-ingest-file",
    response_model=Union[PluginIngestFileResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "Plugins", "kb-server-connection"],
    summary="Ingest File with Plugin",
    description="""Upload and ingest a file to a specific knowledge base using a named plugin and its parameters via the KB server.
    Requires multipart/form-data with 'file', 'plugin_name', and optionally plugin-specific parameters.
    Requires KB server to be available.

Example Request (using simple_file_processor):
```bash
curl -X POST 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_1/plugin-ingest-file' \\
  -H 'Authorization: Bearer <user_token>' \\
  -F 'plugin_name=simple_file_processor' \\
  -F 'file=@/path/to/document.pdf' \\
  -F 'chunk_size=1200' \\
  -F 'chunk_overlap=250'
```

Example Success Response:
```json
{
  "status": "success",
  "message": "File ingestion started successfully.",
  "task_id": "ingest_task_123" # Optional, if KB server returns a task ID
}
```

Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
Example Error Response (Invalid Plugin):
```json
{
  "detail": "Plugin 'invalid_plugin' not found on KB server"
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "File ingestion started successfully or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "Knowledge Base or Plugin not found"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "requestBody": {
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "plugin_name": {"type": "string"},
                            "file": {"type": "string", "format": "binary"},
                            # Plugin parameters are dynamic, cannot be strictly defined here
                            # Indicate that other form fields are possible
                        },
                        "required": ["plugin_name", "file"]
                    }
                }
            }
        },
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X POST 'http://localhost:8000/creator/knowledgebases/kb/kb_uuid_1/plugin-ingest-file' \\
  -H 'Authorization: Bearer <user_token>' \\
  -F 'plugin_name=simple_file_processor' \\
  -F 'file=@/path/to/document.pdf' \\
  -F 'chunk_size=1200' \\
  -F 'chunk_overlap=250'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def plugin_ingest_file(
    kb_id: str,
    plugin_name: str = Form(...),
    file: UploadFile = File(...),
    request: Request = None,
):
    """
    Upload and ingest a file to a knowledge base using a specific plugin
    """
    logger.info(f"Ingesting file to knowledge base {kb_id} using plugin {plugin_name}")
    
    try:
        # Get creator user from the request first to get organization context
        creator_user = await authenticate_creator_user(request)
        
        # Check if KB server is available (using user's organization config)
        if not await kb_server_manager.is_kb_server_available(creator_user):
            logger.error("KB server is not available")
            raise HTTPException(
                status_code=503,
                detail="KB server is not available"
            )
        db_manager = LambDatabaseManager()
        
        # Check access
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        
        if not can_access:
            raise HTTPException(status_code=404, detail="KB not found")
        
        # Only owner can ingest
        if access_type != 'owner':
            raise HTTPException(
                status_code=403,
                detail="Only KB owner can ingest files. You have read-only access to this shared KB."
            )
        
        # Verify plugin name is not an index but a valid plugin name
        plugins = await kb_server_manager.get_ingestion_plugins()
        plugin_map = {}
        
        # Create a map of indices to plugin names
        if isinstance(plugins, list):
            for i, plugin in enumerate(plugins):
                plugin_map[str(i)] = plugin.get('name')
        elif isinstance(plugins, dict) and 'plugins' in plugins:
            for i, plugin in enumerate(plugins['plugins']):
                plugin_map[str(i)] = plugin.get('name')
        
        # If plugin_name is a number, try to convert it to the actual name
        if plugin_name.isdigit() and plugin_name in plugin_map:
            original_plugin_name = plugin_name
            plugin_name = plugin_map[plugin_name]
            logger.info(f"Converting plugin index {original_plugin_name} to actual plugin name: {plugin_name}")
        
        # Extract plugin parameters from form data
        form_data = await request.form()
        plugin_params = {}
        
        # Log the raw form data received
        logger.info(f"Raw form data received for plugin ingest: {form_data}")
        
        # Extract all form fields that aren't the file or plugin_name as potential plugin parameters
        processed_keys = set()
        for key in form_data.keys():
            if key in ["file", "plugin_name"] or key in processed_keys:
                continue
            processed_keys.add(key)
            
            # Get all values for this key (supports arrays sent as multiple form fields)
            values = form_data.getlist(key)
            
            if len(values) > 1:
                # Multiple values = array parameter
                parsed_values = []
                for v in values:
                    if v.isdigit():
                        parsed_values.append(int(v))
                    elif v.lower() in ["true", "false"]:
                        parsed_values.append(v.lower() == "true")
                    else:
                        parsed_values.append(v)
                plugin_params[key] = parsed_values
            else:
                value = values[0]
                if value.isdigit():
                    plugin_params[key] = int(value)
                elif value.lower() in ["true", "false"]:
                    plugin_params[key] = value.lower() == "true"
                else:
                    plugin_params[key] = value
        
        # Log the extracted plugin parameters
        logger.info(f"Extracted plugin parameters: {plugin_params}")
        logger.info(f"Using actual plugin name: {plugin_name}")

        # Call the plugin ingest file method
        result = await kb_server_manager.plugin_ingest_file(
            kb_id=kb_id,
            file=file,
            plugin_name=plugin_name,
            plugin_params=plugin_params,
            creator_user=creator_user
        )
        
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error ingesting file with plugin: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error ingesting file with plugin: {str(e)}"
        )


@router.post(
    "/kb/{kb_id}/plugin-ingest-base",
    response_model=Union[PluginIngestFileResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "Plugins", "kb-server-connection"],
    summary="Run base (no-file) ingestion plugin",
    description="""Run an ingestion plugin that does not require a user-uploaded file (e.g. remote resource ingestion).\n\nThis endpoint fabricates a tiny in-memory placeholder file so it can leverage the existing file-based ingestion path in the KB server (`/collections/{id}/ingest-file`). For plugins like `youtube_transcript_ingest` that can optionally read a local file of URLs, we embed the provided `video_url` (if any) as the file content so either code path works.\n\nExample Request:\n```bash\ncurl -X POST 'http://localhost:8000/creator/knowledgebases/kb/1/plugin-ingest-base' \\n  -H 'Authorization: Bearer <user_token>' \\n  -H 'Content-Type: application/json' \\n  -d '{\n    "plugin_name": "youtube_transcript_ingest",\n    "parameters": {"video_url": "https://www.youtube.com/watch?v=XXXX", "language": "es"}\n  }'\n```\n""",
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Base ingestion started successfully"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "Knowledge Base or Plugin not found"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    }
)
async def plugin_ingest_base(
    kb_id: str,
    body: BasePluginIngestRequest,
    request: Request
):
    """Run an ingestion plugin without a direct file upload from the user.\n\nCreates an in-memory placeholder text file (optionally containing URL lines if helpful) and then reuses the existing `plugin_ingest_file` pipeline so we do not need to duplicate ownership / permission checks or low-level multipart handling logic in the KB server layer."""
    logger.info(f"Base ingestion requested for KB {kb_id} using plugin {body.plugin_name} with params: {body.parameters}")
    try:
        creator_user = await authenticate_creator_user(request)
        
        if not await kb_server_manager.is_kb_server_available(creator_user):
            logger.error("KB server is not available for base ingestion")
            raise HTTPException(status_code=503, detail="KB server is not available")
        db_manager = LambDatabaseManager()
        
        # Check access
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        
        if not can_access:
            raise HTTPException(status_code=404, detail="KB not found")
        
        # Only owner can ingest
        if access_type != 'owner':
            raise HTTPException(
                status_code=403,
                detail="Only KB owner can ingest files. You have read-only access to this shared KB."
            )


        # Build placeholder file content and generate a meaningful, filesystem-safe filename
        import re
        from urllib.parse import urlparse
        import io as _io
        
        try:
            import httpx
            HTTPX_AVAILABLE = True
        except ImportError:
            HTTPX_AVAILABLE = False
            logger.warning("httpx not available, will use basic filename generation")
        
        try:
            from bs4 import BeautifulSoup
            BS4_AVAILABLE = True
        except ImportError:
            BS4_AVAILABLE = False
            logger.warning("beautifulsoup4 not available, will use basic filename generation")

        def slugify(text: str, max_length: int = 80) -> str:
            """Convert text to a filesystem-safe slug."""
            text = text.strip().lower()
            text = re.sub(r'[^\w\s-]', '', text)
            text = re.sub(r'[-\s]+', '_', text)
            return text[:max_length]

        async def get_youtube_title(video_url: str) -> str:
            """Try to extract YouTube video title using yt-dlp or web scraping."""
            # First try with yt-dlp if available
            try:
                import yt_dlp
                ydl_opts = {
                    'quiet': True,
                    'no_warnings': True,
                    'skip_download': True,
                    'extract_flat': True,
                }
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(video_url, download=False)
                    if info and 'title' in info:
                        return info['title']
            except Exception as e:
                logger.warning(f"yt-dlp failed to get YouTube title: {e}")
            
            # Fallback: scrape the page if httpx and bs4 are available
            if not HTTPX_AVAILABLE or not BS4_AVAILABLE:
                return None
                
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    response = await client.get(video_url, follow_redirects=True)
                    if response.status_code == 200:
                        soup = BeautifulSoup(response.text, 'html.parser')
                        # YouTube stores title in meta tags and title element
                        title_tag = soup.find('meta', property='og:title')
                        if title_tag and title_tag.get('content'):
                            return title_tag['content']
                        title_element = soup.find('title')
                        if title_element:
                            title = title_element.get_text().replace(' - YouTube', '').strip()
                            return title
            except Exception as e:
                logger.warning(f"Web scraping failed to get YouTube title: {e}")
            
            return None

        async def get_web_page_title(url: str) -> str:
            """Try to extract web page title."""
            if not HTTPX_AVAILABLE or not BS4_AVAILABLE:
                return None
                
            try:
                async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                    response = await client.get(url, headers={
                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
                    })
                    if response.status_code == 200:
                        soup = BeautifulSoup(response.text, 'html.parser')
                        # Try og:title first (more reliable)
                        og_title = soup.find('meta', property='og:title')
                        if og_title and og_title.get('content'):
                            return og_title['content']
                        # Fallback to title element
                        title = soup.find('title')
                        if title:
                            return title.get_text().strip()
            except Exception as e:
                logger.warning(f"Failed to get web page title for {url}: {e}")
            
            return None

        content_bytes = b""
        meaningful_filename = "base_ingest_placeholder.txt"

        if isinstance(body.parameters, dict):
            # For youtube_transcript_ingest, embed video_url as file content if present
            if body.plugin_name == "youtube_transcript_ingest" and "video_url" in body.parameters:
                video_url = body.parameters["video_url"]
                if isinstance(video_url, str):
                    content_bytes = (video_url.strip() + "\n").encode("utf-8")
                    # Try to get the actual video title
                    video_title = await get_youtube_title(video_url)
                    if video_title:
                        # Use the video title as filename with yt: prefix
                        meaningful_filename = f"yt:{slugify(video_title)}.txt"
                        logger.info(f"Using YouTube video title as filename: {meaningful_filename}")
                    else:
                        # Fallback: Extract YouTube video ID
                        video_id_match = re.search(r'(?:v=|/)([A-Za-z0-9_-]{11})', video_url)
                        if video_id_match:
                            video_id = video_id_match.group(1)
                            meaningful_filename = f"yt:{video_id}.txt"
                        else:
                            meaningful_filename = "yt:youtube_transcript.txt"
                        logger.info(f"Could not get YouTube title, using fallback: {meaningful_filename}")
            # For url_ingest, embed url as file content if present
            elif body.plugin_name == "url_ingest" and "url" in body.parameters:
                url_param = body.parameters["url"]
                if isinstance(url_param, str):
                    content_bytes = (url_param.strip() + "\n").encode("utf-8")
                    # Try to get the actual page title
                    page_title = await get_web_page_title(url_param)
                    if page_title:
                        # Use the page title as filename with url: prefix
                        meaningful_filename = f"url:{slugify(page_title)}.txt"
                        logger.info(f"Using web page title as filename: {meaningful_filename}")
                    else:
                        # Fallback: use domain and path
                        parsed = urlparse(url_param)
                        domain = parsed.netloc.replace("www.", "").replace(".", "_") if parsed.netloc else "url"
                        path = parsed.path.strip("/").replace("/", "_")[:30] if parsed.path != "/" else ""
                        if path:
                            meaningful_filename = f"url:{domain}_{path}.txt"
                        else:
                            meaningful_filename = f"url:{domain}.txt"
                        
                        # Clean filename
                        meaningful_filename = "".join(c for c in meaningful_filename if c.isalnum() or c in "._-:")[:80]
                        logger.info(f"Could not get page title, using domain/path: {meaningful_filename}")
            else:
                # Fallback for other plugins: try to use a parameter as identifier
                for key, value in body.parameters.items():
                    if isinstance(value, str) and value:
                        safe_val = value[:30].replace("/", "_").replace(".", "_")
                        safe_val = "".join(c for c in safe_val if c.isalnum() or c == "_")
                        meaningful_filename = f"{body.plugin_name}_{safe_val}.txt"
                        break

        class InMemoryUploadFile:
            def __init__(self, filename: str, data: bytes, content_type: str = "text/plain"):
                self.filename = filename
                self._data = data
                self.file = _io.BytesIO(data)
                self.content_type = content_type

            async def read(self):  # Matches UploadFile.read signature
                return self._data

        placeholder_file = InMemoryUploadFile(
            filename=meaningful_filename,
            data=content_bytes,
            content_type="text/plain"
        )

        result = await kb_server_manager.plugin_ingest_file(
            kb_id=kb_id,
            file=placeholder_file,
            plugin_name=body.plugin_name,
            plugin_params=body.parameters or {},
            creator_user=creator_user
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error running base ingestion plugin: {e}")
        raise HTTPException(status_code=500, detail=f"Error running base ingestion plugin: {e}")


# --- Query Plugins Endpoint ---

class QueryPlugin(BaseModel):
    name: str
    description: str
    parameters: Dict[str, Dict[str, Any]]
    mode: Optional[str] = None

class GetQueryPluginsResponse(BaseModel):
    plugins: List[QueryPlugin]

@router.get(
    "/query-plugins",
    response_model=Union[GetQueryPluginsResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "Plugins", "kb-server-connection"],
    summary="Get Query Plugins",
    description="""Get a list of available query plugins and their parameters from the KB server.
    Requires KB server to be available.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/knowledgebases/query-plugins' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "plugins": [
    {
      "name": "simple_query",
      "description": "Performs a simple vector search.",
      "parameters": {
        "top_k": {
          "type": "integer",
          "description": "Number of results to return.",
          "default": 5,
          "required": false
        },
        "threshold": {
          "type": "float",
          "description": "Similarity threshold.",
          "default": 0.7,
          "required": false
        }
        # ... other parameters ...
      }
    }
    # ... other plugins ...
  ]
}
```
Example Response (KB Server Offline):
```json
{
  "status": "error",
  "message": "Knowledge Base server offline",
  "kb_server_available": false
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Successfully retrieved query plugins or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        500: {"model": ErrorResponseDetail, "description": "Internal server error or KB server communication failure"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "Knowledge Base server is offline or not configured"}
    },
    openapi_extra={
        "x-codeSamples": [
            {
                "lang": "curl",
                "source": """
curl -X GET 'http://localhost:8000/creator/knowledgebases/query-plugins' \\
-H 'Authorization: Bearer <user_token>'
                """,
                "description": "Example cURL request"
            }
        ]
    }
)
async def get_query_plugins(request: Request):
    """
    Get a list of available query plugins and their parameters
    """
    logger.info("Getting available query plugins")

    try:
        # Authenticate user first to get organization context
        creator_user = await authenticate_creator_user(request)
        
        # Check if KB server is available (using user's organization config)
        if not await kb_server_manager.is_kb_server_available(creator_user):
            logger.warning("KB server is not available for query plugins")
            # Return the standard offline response object
            return KnowledgeBaseServerOfflineResponse()

        # Use the same organization-specific server as the availability check.
        plugins = await kb_server_manager.get_query_plugins(creator_user)
        logger.info(f"KB-router: Query Plugins received: {len(plugins) if isinstance(plugins, list) else 'Invalid format'}")

        # Return the plugins wrapped in a dictionary matching the response model
        if isinstance(plugins, list):
             return {"plugins": plugins}
        else:
            # Log error if the manager returned something unexpected
            logger.error(f"Unexpected response type from kb_server_manager.get_query_plugins: {type(plugins)}")
            raise HTTPException(status_code=500, detail="Unexpected response format from KB server manager for query plugins.")

    except HTTPException as he:
        # Re-raise HTTPExceptions (like 401, 503 from manager)
        raise he
    except Exception as e:
        logger.error(f"Error getting query plugins: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error getting query plugins: {str(e)}"
        )


# --- Ingestion Status API Endpoints --- #

@router.get(
    "/kb/{kb_id}/ingestion-jobs",
    response_model=Union[IngestionJobListResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "Ingestion Status", "kb-server-connection"],
    summary="List Ingestion Jobs",
    description="""List all ingestion jobs for a knowledge base with filtering and pagination.
    
Query Parameters:
- status: Filter by job status (pending, processing, completed, failed, cancelled)
- limit: Max items to return (1-200, default 50)
- offset: Items to skip for pagination
- sort_by: Field to sort by (created_at, updated_at, status, original_filename)
- sort_order: Sort order (asc, desc)

Example Response:
```json
{
  "total": 15,
  "items": [
    {
      "id": 5,
      "job_id": 5,
      "original_filename": "report.pdf",
      "status": "completed",
      "document_count": 25,
      "progress": {"current": 25, "total": 25, "percentage": 100.0, "message": "Completed"}
    }
  ],
  "limit": 50,
  "offset": 0,
  "has_more": false
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "List of ingestion jobs or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "Knowledge Base not found"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "KB server offline"}
    }
)
async def list_ingestion_jobs(
    kb_id: str,
    request: Request,
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    sort_by: str = "created_at",
    sort_order: str = "desc"
):
    """List all ingestion jobs for a knowledge base"""
    logger.info(f"Listing ingestion jobs for KB {kb_id}, status={status}, limit={limit}, offset={offset}")
    
    try:
        creator_user = await authenticate_creator_user(request)
        
        if not await kb_server_manager.is_kb_server_available(creator_user):
            return KnowledgeBaseServerOfflineResponse()
        
        # Check access to KB
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        if not can_access:
            raise HTTPException(status_code=404, detail="Knowledge Base not found")
        
        # Get ingestion jobs from KB server
        result = await kb_server_manager.list_ingestion_jobs(
            kb_id=kb_id,
            creator_user=creator_user,
            status=status,
            limit=limit,
            offset=offset,
            sort_by=sort_by,
            sort_order=sort_order
        )
        
        return result
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing ingestion jobs: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error listing ingestion jobs: {str(e)}")


@router.get(
    "/kb/{kb_id}/ingestion-jobs/{job_id}",
    response_model=Union[IngestionJobResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "Ingestion Status", "kb-server-connection"],
    summary="Get Ingestion Job Status",
    description="""Get detailed status of a specific ingestion job. Use this for polling progress.
    
Example Response (Processing):
```json
{
  "id": 5,
  "job_id": 5,
  "original_filename": "large_document.pdf",
  "status": "processing",
  "progress": {
    "current": 67,
    "total": 150,
    "percentage": 44.67,
    "message": "Adding chunks to collection..."
  }
}
```

Example Response (Failed):
```json
{
  "id": 6,
  "original_filename": "corrupted.pdf",
  "status": "failed",
  "error_message": "Document conversion failed: Invalid PDF format",
  "error_details": {...}
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Ingestion job status or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "Job or KB not found"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "KB server offline"}
    }
)
async def get_ingestion_job_status(
    kb_id: str,
    job_id: int,
    request: Request
):
    """Get status of a specific ingestion job"""
    logger.info(f"Getting ingestion job status: KB {kb_id}, Job {job_id}")
    
    try:
        creator_user = await authenticate_creator_user(request)
        
        if not await kb_server_manager.is_kb_server_available(creator_user):
            return KnowledgeBaseServerOfflineResponse()
        
        # Check access to KB
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        if not can_access:
            raise HTTPException(status_code=404, detail="Knowledge Base not found")
        
        # Get job status from KB server
        result = await kb_server_manager.get_ingestion_job_status(
            kb_id=kb_id,
            job_id=job_id,
            creator_user=creator_user
        )
        
        return result
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting ingestion job status: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error getting ingestion job status: {str(e)}")


@router.get(
    "/kb/{kb_id}/ingestion-status",
    response_model=Union[IngestionStatusSummary, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "Ingestion Status", "kb-server-connection"],
    summary="Get Ingestion Status Summary",
    description="""Get a summary of all ingestion jobs for a knowledge base.
    
Example Response:
```json
{
  "collection_id": 1,
  "total_jobs": 15,
  "by_status": {
    "completed": 12,
    "processing": 2,
    "failed": 1
  },
  "currently_processing": 2,
  "recent_failures": [...]
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Ingestion status summary or KB server status"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        404: {"model": ErrorResponseDetail, "description": "KB not found"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "KB server offline"}
    }
)
async def get_ingestion_status_summary(
    kb_id: str,
    request: Request
):
    """Get summary of ingestion job statuses for a collection"""
    logger.info(f"Getting ingestion status summary for KB {kb_id}")
    
    try:
        creator_user = await authenticate_creator_user(request)
        
        if not await kb_server_manager.is_kb_server_available(creator_user):
            return KnowledgeBaseServerOfflineResponse()
        
        # Check access to KB
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        if not can_access:
            raise HTTPException(status_code=404, detail="Knowledge Base not found")
        
        # Get status summary from KB server
        result = await kb_server_manager.get_ingestion_status_summary(
            kb_id=kb_id,
            creator_user=creator_user
        )
        
        return result
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting ingestion status summary: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error getting ingestion status summary: {str(e)}")


@router.post(
    "/kb/{kb_id}/ingestion-jobs/{job_id}/retry",
    response_model=Union[IngestionJobResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "Ingestion Status", "kb-server-connection"],
    summary="Retry Failed Ingestion Job",
    description="""Retry a failed ingestion job. Only jobs with status 'failed' can be retried.
    
Optionally provide override_params to use different plugin parameters.

Example Request:
```json
{
  "override_params": {
    "chunk_size": 500
  }
}
```

Example Response:
```json
{
  "id": 6,
  "status": "pending",
  "progress": {"message": "Queued for retry"}
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Job queued for retry"},
        400: {"model": ErrorResponseDetail, "description": "Job cannot be retried"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        403: {"model": ErrorResponseDetail, "description": "Not authorized to retry"},
        404: {"model": ErrorResponseDetail, "description": "Job or KB not found"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "KB server offline"}
    }
)
async def retry_ingestion_job(
    kb_id: str,
    job_id: int,
    request: Request,
    body: Optional[RetryJobRequest] = None
):
    """Retry a failed ingestion job"""
    logger.info(f"Retrying ingestion job: KB {kb_id}, Job {job_id}")
    
    try:
        creator_user = await authenticate_creator_user(request)
        
        if not await kb_server_manager.is_kb_server_available(creator_user):
            return KnowledgeBaseServerOfflineResponse()
        
        # Check access - only owner can retry
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        if not can_access:
            raise HTTPException(status_code=404, detail="Knowledge Base not found")
        if access_type != 'owner':
            raise HTTPException(status_code=403, detail="Only KB owner can retry ingestion jobs")
        
        # Retry the job
        override_params = body.override_params if body else None
        result = await kb_server_manager.retry_ingestion_job(
            kb_id=kb_id,
            job_id=job_id,
            creator_user=creator_user,
            override_params=override_params
        )
        
        return result
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrying ingestion job: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error retrying ingestion job: {str(e)}")


@router.post(
    "/kb/{kb_id}/ingestion-jobs/{job_id}/cancel",
    response_model=Union[IngestionJobResponse, KnowledgeBaseServerOfflineResponse],
    tags=["Knowledge Base Management", "Ingestion Status", "kb-server-connection"],
    summary="Cancel Ingestion Job",
    description="""Cancel a pending or processing ingestion job.
    
Note: Cancellation is best-effort. The current processing step may complete before cancellation takes effect.

Example Response:
```json
{
  "id": 5,
  "status": "cancelled",
  "progress": {"message": "Cancelled by user"}
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Job cancelled"},
        400: {"model": ErrorResponseDetail, "description": "Job cannot be cancelled"},
        401: {"model": ErrorResponseDetail, "description": "Authentication failed"},
        403: {"model": ErrorResponseDetail, "description": "Not authorized to cancel"},
        404: {"model": ErrorResponseDetail, "description": "Job or KB not found"},
        503: {"model": KnowledgeBaseServerOfflineResponse, "description": "KB server offline"}
    }
)
async def cancel_ingestion_job(
    kb_id: str,
    job_id: int,
    request: Request
):
    """Cancel a pending or processing ingestion job"""
    logger.info(f"Cancelling ingestion job: KB {kb_id}, Job {job_id}")
    
    try:
        creator_user = await authenticate_creator_user(request)
        
        if not await kb_server_manager.is_kb_server_available(creator_user):
            return KnowledgeBaseServerOfflineResponse()
        
        # Check access - only owner can cancel
        can_access, access_type = db_manager.user_can_access_kb(kb_id, creator_user['id'])
        if not can_access:
            raise HTTPException(status_code=404, detail="Knowledge Base not found")
        if access_type != 'owner':
            raise HTTPException(status_code=403, detail="Only KB owner can cancel ingestion jobs")
        
        # Cancel the job
        result = await kb_server_manager.cancel_ingestion_job(
            kb_id=kb_id,
            job_id=job_id,
            creator_user=creator_user
        )
        
        return result
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error cancelling ingestion job: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error cancelling ingestion job: {str(e)}")


# --- End Ingestion Status API Endpoints --- #

