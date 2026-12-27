from fastapi import APIRouter, Request, HTTPException, Depends, Query, Response
from fastapi.security import HTTPBearer
from pydantic import BaseModel, StrictBool, ValidationError
import httpx
from dotenv import load_dotenv
from creator_interface.openai_connect import OpenAIConnector
from lamb.database_manager import LambDatabaseManager
# Replaced HTTP endpoint imports with service layer
from lamb.services.assistant_service import AssistantService
from lamb.services.rag_collections import RagCollectionsError, engine_errors, resolve_for_user
from lamb.completions import fixed_document
from lamb.knowledge import figures
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.services.assistant_config_rules import config_errors, old_material, rule_inputs
from lamb.attachment_rules import InvalidAttachmentLimit, validate_limit
from lamb.completions.generation_options import InvalidTemperature, validate_temperature
from lamb.assistant_model_config import InvalidModelRole, validate_model_role
from lamb.services.organization_service import OrganizationService
from creator_interface.assistant_defaults import read_defaults, require_defaults_admin
from creator_interface.request_data import assistant_input, invalid, read_object
from lamb.auth_context import allows_organization_shares, AuthContext, get_auth_context
from lamb.assistant_availability import InvalidAvailability, set_enabled
from lamb.teams.workspace import mark_team_drafts
from creator_interface.list_page import ListPage
from typing import Literal
from typing import Optional, List, Dict, Any, Tuple, Union
import re
from .openai_connect import OpenAIConnector
import json
from fastapi.responses import JSONResponse
import unicodedata
from lamb.lamb_classes import Assistant
import config
from utils.name_sanitizer import sanitize_assistant_name_with_prefix
from lamb.logging_config import get_logger

# Configuration
# Use LAMB_BACKEND_HOST for internal server-to-server requests
PIPELINES_HOST = config.LAMB_BACKEND_HOST
LAMB_BEARER_TOKEN = config.LAMB_BEARER_TOKEN
db_manager = LambDatabaseManager()

# --- Pydantic Models for Assistant Router --- #

class AvailabilityChange(BaseModel):
    enabled: StrictBool
    model_config = {"extra": "forbid"}


class AssistantCreateBody(BaseModel):
    enabled: StrictBool = True
    name: str
    description: Optional[str] = ""
    instructions: Optional[str] = "" # Fallback for system_prompt
    system_prompt: Optional[str] = ""
    prompt_template: Optional[str] = ""
    api_callback: Optional[str] = ""  # Kept for backward compatibility
    metadata: Optional[str] = ""  # New field - source of truth
    RAG_Top_k: Optional[int] = 3
    RAG_collections: Optional[str] = ""

class AssistantPublishResponse(BaseModel):
    message: str
    group_id: str
    model_id: str

    model_config = {
        'protected_namespaces': (),
    }

class AssistantCreateResponse(BaseModel):
    assistant_id: int
    enabled: bool = True
    name: str
    description: Optional[str]
    owner: str
    publish_status: Optional[AssistantPublishResponse] = None

class AssistantGetResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    owner: str
    organization_id: Optional[int] = None
    api_callback: Optional[str]  # Kept for backward compatibility
    metadata: Optional[str]  # New field - source of truth for frontend
    system_prompt: Optional[str]
    prompt_template: Optional[str]
    RAG_Top_k: Optional[int]
    RAG_collections: Optional[str]
    group_id: Optional[str]
    group_name: Optional[str]
    oauth_consumer_name: Optional[str]
    published_at: Optional[int]
    published: bool # Existing field
    enabled: bool = True
    created_at: Optional[int] = None  # Unix timestamp in seconds
    updated_at: Optional[int] = None  # Unix timestamp in seconds
    # Access control metadata (populated by get_assistant_proxy)
    access_level: Optional[str] = None  # 'full', 'read_only', 'shared', or None
    is_owner: Optional[bool] = None  # Whether the requesting user owns this assistant
    explicitly_shared: bool = False  # A grant, not general access to chat within an organization
    teaches_activity: bool = False
    older_lti_link: bool = False  # A course link made for this assistant alone has opened it
    can_delete_team_draft: bool = False


class GenerateDescriptionRequest(BaseModel):
    # Define fields expected by openai_connector.generate_assistant_description
    # Assuming it needs assistant context like name, instructions etc.
    name: Optional[str] = None
    instructions: Optional[str] = None
    # Add other fields as needed based on OpenAIConnector implementation
    pass

class GenerateDescriptionResponse(BaseModel):
    description: str
    status: str

class AssistantUpdateResponse(BaseModel):
    assistant_id: int
    # ... other fields returned by the backend update endpoint ...
    message: str # Assuming a confirmation message



class FileUploadStatus(BaseModel):
    filename: str
    file_id: Optional[str] = None
    status: str
    error: Optional[str] = None

class FileUploadResponse(BaseModel):
    message: str
    files: List[FileUploadStatus]


class AssistantListPaginatedResponse(BaseModel):
    """Response model for paginated list of assistants for the creator interface."""
    assistants: List[AssistantGetResponse]
    total_count: int

class ErrorResponseDetail(BaseModel):
    detail: Union[str, Dict[str, Any]] # Allow string or detailed validation error

class SoftDeleteResponse(BaseModel):
    message: str

class PublishRequest(BaseModel):
    publish_status: bool

# --- End Pydantic Models --- #

# Set up logger for assistant router
logger = get_logger(__name__, component="API")

# Load environment variables
load_dotenv()

# Get environment variables
LAMB_HOST = config.LAMB_WEB_HOST
# Note: LAMB_BEARER_TOKEN is configured in config.py and imported at the top
router = APIRouter()

# Initialize security context for dependency injection
security = HTTPBearer()

# --- End OWI Manager instances ---
openai_connector = OpenAIConnector()


@router.post('/prompt-filters/preview')
def preview_prompt_filters(body: Dict[str, Any], auth: AuthContext = Depends(get_auth_context)):
    from lamb.completions.prompt_filters import validated_items, run_filters
    text = body.get('system_prompt', '')
    metadata = body.get('metadata', {})
    if not isinstance(text, str) or not isinstance(metadata, dict):
        raise HTTPException(400, 'Expected a system_prompt string and metadata object.')
    items = validated_items(metadata, text)
    assigned = []
    preview = run_filters(text, items, owner=auth.user.get("email"), org=auth.organization.get("id"),
                          assigned=assigned, validate_only=body.get("validate_only") is True,
                          include_shared=allows_organization_shares(auth))
    if body.get('validate_only') is True:
        return {'valid': True}
    return {'system_prompt': preview, **({"assigned_pages": assigned} if assigned else {})}


def get_creator_user_from_token(auth_header: str) -> Optional[Dict[str, Any]]:
    """
    Get creator user from authentication token.

    Accepts only a JWT issued by LAMB.

    Args:
        auth_header: The authorization header containing the token

    Returns:
        Optional[Dict[str, Any]]: Creator user object if found and valid, None otherwise
        Includes full organization data in 'organization' field for access control
    """
    try:
        if not auth_header:
            logger.error("No authorization header provided")
            return None

        # Strip "Bearer " prefix if present
        clean_token = str(auth_header).replace('Bearer ', '')

        # --- Try LAMB JWT first ---
        from lamb import auth as lamb_auth
        payload = lamb_auth.decode_token(clean_token)

        if payload and not lamb_auth.is_creator_session(payload):
            logger.warning("Rejected an activity token presented as a Creator session")
            return None

        if payload:
            user_email = payload.get("email", "")
            if not user_email:
                logger.error("No email in LAMB JWT payload")
                return None

            creator_user = db_manager.get_creator_user_by_email(user_email)
            if not creator_user:
                logger.error(f"No creator user found for email: {user_email}")
                return None

            # Stored account state wins over the token's copy (#256)
            from lamb.auth_context import apply_account_state
            creator_user = apply_account_state(creator_user, payload.get('role'))
            if not creator_user:
                return None
        else:
            # Only a token LAMB issued is a LAMB session: an Open WebUI session or API key
            # is not offered to Open WebUI for validation any more (see lamb.auth_context).
            logger.debug("Token is not a valid LAMB token")
            return None

        # Fetch full organization data for access control
        organization_id = creator_user.get('organization_id')
        if organization_id:
            organization = db_manager.get_organization_by_id(organization_id)
            if organization:
                creator_user['organization'] = organization
                logger.debug(f"Added organization data for user {user_email}: {organization.get('name', 'Unknown')}")
            else:
                logger.warning(f"Organization {organization_id} not found for user {user_email}")
                creator_user['organization'] = {}
        else:
            logger.warning(f"No organization_id found for user {user_email}")
            creator_user['organization'] = {}

        return creator_user

    except Exception as e:
        logger.error(f"Error getting creator user from token: {str(e)}")
        return None


def is_admin_user(user_or_auth_header) -> bool:
    """
    Check if a user has admin privileges.

    Accepts either:
      - A user dictionary (as returned by get_creator_user_from_token, which
        now always includes a 'role' field enriched from OWI).
      - An authorization header string, in which case OWI is queried directly.

    Args:
        user_or_auth_header: Either a user dictionary or authorization header containing the token

    Returns:
        bool: True if the user is an admin, False otherwise
    """
    try:
        # --- Dict path (from get_creator_user_from_token) ---
        if isinstance(user_or_auth_header, dict):
            user_role = user_or_auth_header.get("role", "")
            if not user_role:
                # Defensive: dict without role field — should not happen if
                # the caller used get_creator_user_from_token(), but log it.
                logger.warning(
                    f"User dictionary has no 'role' field for user id={user_or_auth_header.get('id')}. "
                    "Denying admin access. Ensure get_creator_user_from_token() is the source of this dict."
                )
                return False
            logger.info(f"User role from dictionary: {user_role} (user id={user_or_auth_header.get('id')})")
            return user_role == "admin"

        # --- String path (raw auth header) ---
        if not user_or_auth_header:
            logger.error("No authorization header provided")
            return False

        # Resolve via get_creator_user_from_token (tries LAMB JWT then OWI)
        resolved_user = get_creator_user_from_token(user_or_auth_header)
        if not resolved_user:
            logger.error("Invalid authentication token")
            return False

        user_role = resolved_user.get("role", "")
        logger.info(f"User role from token: {user_role}")
        return user_role == "admin"

    except Exception as e:
        logger.error(f"Error checking admin status: {str(e)}")
        return False


def try_parse_rag_top_k(value: Any) -> int:
    """Helper function to parse RAG_Top_k value with proper validation"""
    try:
        if isinstance(value, str) and not value.strip():
            return 3  # Default for empty string
        parsed = int(value)
        if parsed < 1:
            return 3  # Default for invalid values
        return parsed
    except (ValueError, TypeError):
        return 3  # Default for any parsing errors


def sanitize_filename(filename: str) -> str:
    """Removes or replaces characters unsafe for filenames."""
    # Normalize unicode characters
    filename = unicodedata.normalize('NFKD', filename).encode('ascii', 'ignore').decode('ascii')
    # Remove characters other than letters, numbers, underscore, hyphen, period
    filename = re.sub(r'[^a-zA-Z0-9_.-]', '_', filename)
    # Replace multiple underscores/hyphens with a single one
    filename = re.sub(r'[_.-]+', '_', filename)
    # Remove leading/trailing underscores/hyphens/periods
    filename = filename.strip('_.- ')
    # Limit length (optional)
    return filename[:100] if filename else "assistant_export"


@router.patch("/{assistant_id}/enabled")
def change_availability(assistant_id: int, body: Optional[AvailabilityChange] = None,
                        enabled: Optional[bool] = Query(None), auth: AuthContext = Depends(get_auth_context)):
    """Set enabled in either the JSON body or the query without editing the assistant."""
    access = auth.require_assistant_access(assistant_id, level="owner_or_admin")
    if body is not None:
        if enabled is not None:
            raise HTTPException(422, detail="Pass enabled only once, in the body or the query.")
        enabled = body.enabled
    if enabled is None:
        raise HTTPException(422, detail="The enabled flag is required.")
    try:
        changed = set_enabled(db_manager, assistant_id, enabled)
    except InvalidAvailability as problem:
        raise HTTPException(400, detail=problem.detail) from problem
    if not changed:
        raise HTTPException(404, detail="Assistant not found")
    assistant = db_manager.get_assistant_by_id_with_publication(assistant_id)
    if not assistant:
        raise HTTPException(404, detail="Assistant not found")
    assistant["is_owner"] = access == "owner"
    assistant["access_level"] = "full" if access == "owner" else "read_only"
    return {"success": True, "assistant_id": assistant_id, "enabled": assistant["enabled"],
            "assistant": assistant, "message": "Assistant enabled" if assistant["enabled"] else "Assistant disabled"}


@router.get("/capabilities")
async def get_assistant_capabilities(auth: AuthContext = Depends(get_auth_context), request: Request = None):
    """Use the same authenticated Creator instance for discovery and writes."""
    from lamb.completions.main import list_processors_and_connectors
    from lamb.assistant_model_config import model_configuration, selection_policy
    from lamb.completions.org_config_resolver import OrganizationConfigResolver
    capabilities = await list_processors_and_connectors(auth=auth)
    resolver = OrganizationConfigResolver(auth.user['email'])
    configured = resolver.get_global_default_model_config()
    capabilities = {**capabilities, **selection_policy(resolver, capabilities.get('connectors', {}))}
    defaults = (auth.organization.get('config') or {}).get('assistant_defaults') or {}
    from lamb.aac.brief import capability_map
    installation = await capability_map(auth, request.app.routes if request else ())
    return {**capabilities, **model_configuration(capabilities, defaults, configured), 'capability_map':installation,
            'retrieved_images': figures.allowed(auth.organization),
            'prompt_filters': [{'type': kind, 'target': 'system_prompt', 'run_on': 'conversation_start',
                                'compatible_prompt_processors': capabilities.get('prompt_processors', [])}
                               for kind in ("random", "page")]}


@router.get("/fixed-document")
def get_fixed_document(item_id: str = Query(..., min_length=1, max_length=64), assistant_id: Optional[int] = Query(None),
                       auth: AuthContext = Depends(get_auth_context)):
    """Whether a Library document can be sent whole to an assistant, with ``problem`` as one word if it cannot.
    With ``assistant_id``, the document that this assistant already has, as its owner can use it."""
    if assistant_id is not None:
        auth.require_assistant_access(assistant_id)
        assistant = db_manager.get_assistant_by_id(assistant_id)
        if fixed_document.chosen(assistant.metadata) != item_id:
            raise HTTPException(404, "This assistant has another document or none.")
        return fixed_document.look(item_id, fixed_document.owner_id(assistant.owner)).summary()
    found = fixed_document.look(item_id, auth.user["id"])
    if found.library_id and auth.can_access_library(found.library_id) == "none":
        found = fixed_document.Document(item_id, "missing")
    return found.summary()


def _older_lti_link(assistant_id: int) -> bool:
    from lamb.modules.chat.student import database
    from lamb.native_chat import older_link_used
    with database() as (db, prefix):
        return older_link_used(db, prefix, assistant_id)


REQUIRED_PLUGIN_METADATA_KEYS = (
    "prompt_processor",
    "connector",
    "rag_processor",
)


def validate_update_plugin_metadata(
    original_body: Dict[str, Any]
) -> Tuple[Optional[str], Optional[str]]:
    """
    Validate assistant plugin metadata for updates.

    Updates must provide complete plugin metadata so the backend never replaces a
    valid stored configuration with partial or blank data.

    Returns:
        Tuple[Optional[str], Optional[str]]: (normalized_metadata_json, error_message)
    """
    raw_metadata = original_body.get("metadata", original_body.get("api_callback"))

    if raw_metadata is None:
        return None, (
            "Assistant updates must include metadata with prompt_processor, "
            "rag_processor and either model_role or a connector."
        )

    if isinstance(raw_metadata, dict):
        metadata_dict = raw_metadata
    elif isinstance(raw_metadata, str):
        if not raw_metadata.strip():
            return None, "Assistant metadata cannot be empty on update."
        try:
            parsed = json.loads(raw_metadata)
        except json.JSONDecodeError as e:
            return None, f"Assistant metadata must be valid JSON: {str(e)}"
        if not isinstance(parsed, dict):
            return None, "Assistant metadata must be a JSON object."
        metadata_dict = parsed
    else:
        return None, "Assistant metadata must be a JSON string or object."

    try:
        validate_model_role(metadata_dict)
    except InvalidModelRole as exc:
        return None, str(exc)
    required = ("prompt_processor", "rag_processor") if "model_role" in metadata_dict else REQUIRED_PLUGIN_METADATA_KEYS
    missing_keys = [
        key for key in required
        if not isinstance(metadata_dict.get(key), str) or not metadata_dict.get(key).strip()
    ]
    if missing_keys:
        return None, (
            "Assistant metadata is incomplete. Missing required plugin fields: "
            + ", ".join(missing_keys)
        )

    normalized_metadata = json.dumps(metadata_dict)
    return normalized_metadata, None


def _ensure_metadata_defaults(metadata_raw, owner_email: Optional[str] = None):
    """Ensure essential fields have defaults in assistant metadata.

    New assistants follow the organization default. Legacy requests that supply
    part of a named selection retain their previous completion behavior.
    """
    as_string = not isinstance(metadata_raw, dict)
    meta = {}
    if isinstance(metadata_raw, dict):
        meta = metadata_raw
    elif isinstance(metadata_raw, str) and metadata_raw.strip():
        try:
            parsed = json.loads(metadata_raw)
            meta = parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            meta = {}

    if not meta.get("prompt_processor"):
        meta["prompt_processor"] = "simple_augment"
    if not meta.get("rag_processor"):
        meta["rag_processor"] = "no_rag"
    if "model_role" in meta:
        return json.dumps(meta) if as_string else meta
    if not meta.get("connector") and not meta.get("llm"):
        meta.pop("connector", None)
        meta.pop("llm", None)
        meta["model_role"] = "default"
        return json.dumps(meta) if as_string else meta
    if owner_email and (not meta.get("connector") or not meta.get("llm")):
        try:
            resolved = OrganizationConfigResolver(owner_email).resolve_model_for_completion(
                meta.get("llm") or None, meta.get("connector") or None)
            if not meta.get("connector"):
                meta["connector"] = resolved["provider"]
            if not meta.get("llm") and meta["connector"] == resolved["provider"]:
                meta["llm"] = resolved["model"]
        except Exception as e:
            logger.warning(f"Could not resolve the organization model for {owner_email}: {e}")
    if not meta.get("connector"):
        meta["connector"] = "openai"

    return json.dumps(meta) if as_string else meta


def _merge_partial_metadata(stored_raw, incoming_raw):
    """A metadata update missing required fields is a partial edit over the stored metadata (#335).

    Complete metadata (what the assistant form sends) replaces the stored value, as before.
    """
    def as_dict(raw):
        if isinstance(raw, dict):
            return dict(raw)
        try:
            parsed = json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
        except (json.JSONDecodeError, TypeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    incoming = as_dict(incoming_raw)
    if incoming is None:
        return incoming_raw
    stored = as_dict(stored_raw) or {}
    # Old API/CLI editors do not know about these. Omission must preserve them;
    # send null (or an empty items list for the filters) to remove them explicitly.
    for key in ('prompt_filters', fixed_document.KEY):
        if key not in incoming and key in stored:
            incoming[key] = stored[key]
    required = ("prompt_processor", "rag_processor", "model_role") if "model_role" in incoming else REQUIRED_PLUGIN_METADATA_KEYS
    if all(isinstance(incoming.get(k), str) and incoming[k].strip() for k in required):
        return json.dumps(incoming) if isinstance(incoming_raw, str) else incoming
    # Match the CLI and LEGATUS when a client changes just one flag.
    # An explicit empty object or null still clears the capability settings.
    flags = incoming.get("capabilities")
    if isinstance(flags, dict) and flags and isinstance(stored.get("capabilities"), dict):
        incoming["capabilities"] = {**stored["capabilities"], **flags}
    merged = stored
    if "model_role" in incoming:
        merged.pop("connector", None)
        merged.pop("llm", None)
    elif "connector" in incoming or "llm" in incoming:
        merged.pop("model_role", None)
    merged.update(incoming)
    return json.dumps(merged) if isinstance(incoming_raw, str) else merged


def prepare_assistant_body(
    original_body: Dict[str, Any], 
    creator_user: Dict[str, Any], 
    sanitized_prefixed_name: Optional[str] = None
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Prepare the assistant body with proper formatting and validation

    Args:
        original_body: The original request body
        creator_user: The creator user object
        sanitized_prefixed_name: Optional pre-sanitized and prefixed name (if None, will create from original)

    Returns:
        Tuple[Optional[Dict[str, Any]], Optional[str]]: (prepared body, error message if any)
    """
    try:
        # Validate and get original name
        original_name = original_body.get("name", "")
        if not original_name:
            return None, "Assistant name is required"

        # Use provided sanitized name or create prefixed name
        if sanitized_prefixed_name:
            prefixed_name = sanitized_prefixed_name
        else:
            # Fallback: create prefixed name (for backward compatibility)
            prefixed_name = f"{creator_user['id']}_{original_name}"

        metadata = _ensure_metadata_defaults(original_body.get("metadata", original_body.get("api_callback", "")),
                                             creator_user.get('email'))
        parsed_metadata = json.loads(metadata) if isinstance(metadata, str) else metadata
        try:
            validate_model_role(parsed_metadata)
        except InvalidModelRole as exc:
            return None, str(exc)
        if isinstance(metadata, dict):
            metadata = json.dumps(metadata)
        from lamb.completions.prompt_filters import validate_definition
        validate_temperature(parsed_metadata)
        validate_limit(parsed_metadata)
        validate_definition(parsed_metadata, original_body.get("system_prompt", original_body.get("instructions", "")))
        prompt_template = original_body.get("prompt_template", "")
        # Only default new, omitted templates for the built-in augmentation path.
        # Explicit templates (including empty ones) and custom processors retain their semantics.
        if ("prompt_template" not in original_body
                and parsed_metadata.get("prompt_processor") == "simple_augment"
                and parsed_metadata.get("rag_processor") in {
                    "context_aware_rag", "rubric_rag"}):
            prompt_template = "Context:\n{context}\n\nUser: {user_input}"

        # Build the body according to Assistant class structure
        new_body = {
            "name": prefixed_name,  # Use prefixed name
            "description": original_body.get("description", ""),
            # Use email from creator user object
            "owner": creator_user['email'],
            # Handle metadata as source of truth, copy to api_callback for backward compatibility
            # Ensure essential defaults (prompt_processor) are set
            "metadata": metadata,
            "api_callback": metadata,
            # Check for system_prompt first, then instructions as fallback
            "system_prompt": original_body.get("system_prompt", original_body.get("instructions", "")),
            "prompt_template": prompt_template,
            # These are still expected by the backend but we'll pass empty strings
            "pre_retrieval_endpoint": "",
            "post_retrieval_endpoint": "",
            "RAG_endpoint": "",
            # Validate and convert RAG_Top_k
            "RAG_Top_k": try_parse_rag_top_k(original_body.get("RAG_Top_k", 3)),
            "RAG_collections": original_body.get("RAG_collections", "")
        }

        # A partial edit must preserve the state that is live at write time.
        if "enabled" in original_body:
            if not isinstance(original_body["enabled"], bool):
                return None, "enabled must be a boolean"
            new_body["enabled"] = original_body["enabled"]

        # Remove None values
        new_body = {k: v for k, v in new_body.items() if v is not None}

        return new_body, None

    except (InvalidTemperature, InvalidAttachmentLimit) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as e:
        logger.error(f"Error preparing assistant body: {str(e)}")
        return None, f"Error preparing assistant body: {str(e)}"


@router.post(
    "/create_assistant",
    tags=["Assistant Management"],
    summary="Create and Publish Assistant",
    description="""Endpoint to create a new assistant and immediately publish it.
    It automatically prefixes the assistant name with the creator's ID,
    creates the assistant in the database, and sets up the publication record.

Example curl Request:
```bash
curl -X POST 'http://localhost:9099/creator/assistant/create_assistant' \
-H 'Authorization: Bearer <user_token>' \
-H 'Content-Type: application/json' \
-d '{
  "name": "My_Course_Helper",
  "description": "Assists students with course materials.",
  "system_prompt": "You are a helpful assistant...",
  "RAG_Top_k": 5,
  "RAG_collections": "kb_uuid_1"
}'
```

Example Success Response (Returns the full state of the created+published assistant):
```json
{
  "id": 123,
  "name": "1_My_Course_Helper",
  "description": "Assists students with course materials.",
  "owner": "creator@example.com",
  "api_callback": null,
  "system_prompt": "You are a helpful assistant...",
  "prompt_template": null,

  "RAG_Top_k": 5,
  "RAG_collections": "kb_uuid_1",
  "group_id": "assistant_123",
  "group_name": "assistant_123",
  "oauth_consumer_name": "1_My_Course_Helper",
  "published_at": 1678886400,
  "published": true
}
```
Example Error Response (Validation):
```json
{
  "detail": "Assistant name can only contain letters, numbers, underscores and hyphens. No spaces or special characters allowed."
}
```
Example Error Response (Conflict):
```json
{
  "detail": "An assistant named 'My_Course_Helper' already exists for this owner. Please choose a different name."
}
```
Example Error Response (Publish Conflict):
```json
{
  "detail": "Assistant created but automatic publish failed: OAuth Consumer Name '1_My_Course_Helper' is already in use."
}
```
    """,
    response_model=AssistantCreateResponse,
    status_code=201,
    dependencies=[Depends(security)],
    responses={
        400: {"model": ErrorResponseDetail, "description": "Invalid input data"},
        401: {"model": ErrorResponseDetail, "description": "Invalid authentication"},
        409: {"model": ErrorResponseDetail, "description": "Conflict (Assistant name or OAuth Consumer Name already exists)"},
        422: {"model": ErrorResponseDetail, "description": "Validation Error (e.g., invalid name format)"},
        500: {"model": ErrorResponseDetail, "description": "Internal Server Error"}
    }
)
async def create_assistant_directly(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """
    Creates an assistant and publishes it directly using the database manager.
    Automatically sanitizes assistant names to conform to naming rules.
    """
    try:
        # 1. Get original request body
        original_body = await assistant_input(request)
        original_name = original_body.get("name", "") # Store original name for error messages

        # 2. Authenticate user (provided by AuthContext dependency)
        creator_user = auth.user

        # 3. Validate that name is provided
        if not original_name or not original_name.strip():
            invalid("name", "Assistant name is required")

        # 4. Sanitize name with duplicate checking
        # Create a function to check if prefixed name exists
        def check_assistant_exists(prefixed_name: str) -> bool:
            """Check if an assistant with this name exists for this owner"""
            try:
                existing = db_manager.get_assistant_by_name(
                    prefixed_name,
                    creator_user['email']
                )
                return existing is not None
            except Exception as e:
                logger.warning(f"Error checking assistant existence: {e}")
                return False
        
        # Sanitize and handle duplicates
        sanitized_prefixed_name, sanitized_base_name, was_modified = sanitize_assistant_name_with_prefix(
            user_name=original_name,
            user_id=creator_user['id'],
            check_exists_fn=check_assistant_exists,
            max_length=50
        )
        
        # Log sanitization
        if was_modified:
            logger.info(
                f"Assistant name sanitized: '{original_name}' → '{sanitized_base_name}' "
                f"(prefixed: '{sanitized_prefixed_name}')"
            )
        
        assistant_name = sanitized_prefixed_name

        # 5. Resolve RAG collections to knowledge-base IDs the creator can use (#517)
        try:
            original_body["RAG_collections"] = resolve_for_user(
                original_body.get("RAG_collections", ""), creator_user.get('id'), creator_user.get('organization_id'))
        except RagCollectionsError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        # 6. Prepare assistant data with sanitized name
        new_body, error = prepare_assistant_body(
            original_body, 
            creator_user, 
            sanitized_prefixed_name=sanitized_prefixed_name
        )
        if error:
            raise HTTPException(status_code=400, detail=error)

        # What this RAG configuration needs to work (#335)
        problems = old_material(new_body["api_callback"], new_body.get("RAG_collections")) or config_errors(
            new_body["api_callback"], new_body.get("prompt_template"), new_body.get("RAG_collections"))
        problems += engine_errors(new_body.get("RAG_collections"), rule_inputs(new_body["api_callback"], "", "")[1])
        if problems:
            raise HTTPException(status_code=400, detail=" ".join(problems))

        from lamb.completions.prompt_filters import check_notepads
        check_notepads(new_body, creator_user, include_shared=allows_organization_shares(auth))
        fixed_document.check_saved(new_body["api_callback"], auth, creator_user["email"])

        # 6. Create Assistant in DB
        assistant_id = None
        try:
            # Add organization_id from creator_user
            new_body['organization_id'] = creator_user.get('organization_id')
            assistant_object = Assistant(**new_body) # Validate against Pydantic model
            logger.info(f"Attempting direct DB create for assistant: {assistant_object.name}")
            assistant_id = db_manager.add_assistant(assistant_object)
            if assistant_id is None:
                logger.error(f"DB create failed for '{original_name}' - likely already exists.")
                raise HTTPException(
                    status_code=409, # Conflict
                    detail=f"An assistant named '{original_name}' already exists for this owner. Please choose a different name."
                )
            from lamb.teams.workspace import created
            created(auth, assistant_id)
            logger.info(f"Successfully created assistant {assistant_id} via direct DB call.")
        except HTTPException:
            raise
        except ValidationError as ve:
            logger.error(f"Validation error creating Assistant object: {str(ve)}")
            raise HTTPException(status_code=422, detail=f"Validation error: {str(ve)}")
        except Exception as e:
            logger.error(f"Error during direct DB create: {str(e)}", exc_info=True)
            raise HTTPException(status_code=500, detail=f"Database error during assistant creation: {str(e)}")

        try:
            publish_success = db_manager.publish_assistant(
                assistant_id=assistant_id,
                assistant_name=assistant_name,
                assistant_owner=creator_user['email'],
                group_id=f"assistant_{assistant_id}",
                group_name=f"assistant_{assistant_id}",
                oauth_consumer_name=None,
            )
        except Exception as exc:
            logger.exception("Could not publish new assistant %s", assistant_id)
            raise HTTPException(500, f"Assistant {assistant_id} was created, but publication failed.") from exc
        if not publish_success:
            raise HTTPException(500, f"Assistant {assistant_id} was created, but publication failed.")

        # 7. Fetch Final State from DB
        logger.info(f"Fetching final state for assistant {assistant_id} directly from DB.")
        final_assistant_data = db_manager.get_assistant_by_id_with_publication(assistant_id)
        if not final_assistant_data:
             logger.error(f"Failed to fetch final state for assistant {assistant_id} after create/publish.")
             raise HTTPException(status_code=500, detail="Failed to confirm final assistant state after creation.")

        # 8. Construct and Return the required format
        # Create a dictionary with the required data
        return {
            "assistant_id": final_assistant_data.get('id'),
            "enabled": final_assistant_data['enabled'],
            "name": final_assistant_data.get('name'),
            "description": final_assistant_data.get('description'),
            "owner": final_assistant_data.get('owner'),
            "publish_status": {
                "message": "Assistant published successfully",
                "group_id": final_assistant_data.get('group_id'),
                "model_id": str(final_assistant_data.get('id'))
            }
        }

    except HTTPException as he:
        # Log known HTTP exceptions before re-raising
        logger.error(f"HTTPException in create_assistant_directly: Status={he.status_code}, Detail={he.detail}")
        raise he
    except Exception as e:
        # Catch any other unexpected errors
        logger.exception(f"Unexpected internal server error in create_assistant_directly: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


@router.get(
    "/get_assistant/{assistant_id}",
    tags=["Assistant Management"],
    summary="Get Assistant Details",
    description="""Retrieves a specific assistant owned by the authenticated user,
including its publication status, directly from the database.

Example Request:
```bash
cURL -X GET 'http://localhost:8000/creator/assistant/get_assistant/123' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response (Published Assistant):
```json
{
  "id": 123,
  "name": "1_My Course Helper",
  "description": "Assists students with course materials.",
  "owner": "creator@example.com",
  "api_callback": null,
  "system_prompt": "You are a helpful assistant...",
  "prompt_template": null,

  "RAG_Top_k": 5,
  "RAG_collections": "kb_uuid_1",
  "group_id": "group_uuid_abc",
  "group_name": "assistant_123",
  "oauth_consumer_name": "null",
  "published_at": 1678886400,
  "published": true
}
```
Example Success Response (Unpublished Assistant):
```json
{
  "id": 124,
  "name": "1_Draft Helper",
  "description": "Draft assistant.",
  "owner": "creator@example.com",
  "api_callback": null,
  "system_prompt": "Draft instructions...",
  "prompt_template": null,

  "RAG_Top_k": 3,
  "RAG_collections": null,
  "group_id": null,
  "group_name": null,
  "oauth_consumer_name": null,
  "published_at": null,
  "published": false
}
```
Example Error Response (Not Found):
```json
{
  "detail": "Assistant not found"
}
```
Example Error Response (Forbidden):
```json
{
  "detail": "Assistant not found" 
}
```
    """,
    response_model=AssistantGetResponse,
    dependencies=[Depends(security)],
    responses={
        401: {"description": "Invalid authentication"},
        404: {"description": "Assistant not found or access denied"},
        500: {"description": "Internal server error or database error"}
    }
)
async def get_assistant_proxy(assistant_id: int, request: Request, response: Response, auth: AuthContext = Depends(get_auth_context)):
    """Gets a specific assistant with its publication info directly from the database."""
    logger.info(f"Received request to get assistant ID: {assistant_id} directly from DB.")
    
    # Add cache-control headers to prevent caching of assistant data
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    
    try:
        creator_user = auth.user
        logger.info(f"User {creator_user.get('email')} requesting assistant {assistant_id}.")

        # Get assistant data directly from the database
        logger.info(f"Fetching assistant {assistant_id} directly from database.")
        assistant_data = db_manager.get_assistant_by_id_with_publication(assistant_id)

        # Handle assistant not found
        if not assistant_data:
            logger.warning(f"Assistant {assistant_id} not found in database.")
            raise HTTPException(
                status_code=404,
                detail="Assistant not found"
            )

        # --- Verify Access using AuthContext ---
        auth_access = auth.can_access_assistant(assistant_id)
        if auth_access == "none":
            logger.warning(f"Access denied: User {creator_user['email']} attempted to access assistant {assistant_id} owned by {assistant_data.get('owner')}")
            raise HTTPException(status_code=404, detail="Assistant not found")

        # Map AuthContext access levels to frontend access_level values
        support = getattr(auth, "support_id", None)
        is_owner = auth_access == "owner" and not support
        if support:
            access_level = "read_only"
        elif is_owner:
            access_level = "full"
        elif auth_access == "org_admin":
            access_level = "read_only"
        elif auth_access == "shared":
            access_level = "shared"
        else:
            access_level = "read_only"
        
        # Add access metadata to response so frontend can adjust UI
        assistant_data['access_level'] = access_level
        assistant_data['is_owner'] = is_owner
        mark_team_drafts(db_manager, auth, [assistant_data])
        assistant_data['older_lti_link'] = _older_lti_link(assistant_id)
        from lamb.teacher_access import explicitly_shared, teaches
        assistant_data['explicitly_shared'] = bool(
            not support and not is_owner and explicitly_shared(db_manager, auth, assistant_id))
        assistant_data['teaches_activity'] = bool(
            not support and not is_owner and not assistant_data['explicitly_shared']
            and not getattr(auth, "team", None) and teaches(db_manager, auth, assistant_id))

        # The 'published' field is correctly calculated by the DB function
        # Ensure metadata is populated from api_callback if empty
        if not assistant_data.get('metadata') and assistant_data.get('api_callback'):
            assistant_data['metadata'] = assistant_data['api_callback']
            logger.info(f"Populated metadata from api_callback for assistant {assistant_id}")
        
        # Pydantic validation against AssistantGetResponse happens automatically
        logger.info(f"Successfully retrieved assistant {assistant_id} data for user {creator_user['email']}. Returning.")
        return assistant_data

    except HTTPException as he:
        raise he  # Re-raise HTTP exceptions (like 401, 404 from checks)
    except Exception as e:
        # Catch potential database errors or other issues
        logger.error(f"Error getting assistant {assistant_id} directly from DB: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error: {str(e)}"
        )

@router.get(
    "/{assistant_id}/usage",
    tags=["Assistant Management"],
    summary="Get Assistant Usage & Quota",
    description="Returns current token usage, estimated cost, and quota configuration for an assistant.",
    dependencies=[Depends(security)],
    responses={
        401: {"description": "Invalid authentication"},
        404: {"description": "Assistant not found or access denied"},
    }
)
async def get_assistant_usage(assistant_id: int, auth: AuthContext = Depends(get_auth_context)):
    """Return usage summary and quota config for a single assistant."""
    try:
        # Verify access (owner or org admin can view usage)
        access = auth.can_access_assistant(assistant_id)
        if access == "none":
            raise HTTPException(status_code=404, detail="Assistant not found")

        assistant_data = db_manager.get_assistant_by_id_with_publication(assistant_id)
        if not assistant_data:
            raise HTTPException(status_code=404, detail="Assistant not found")

        # Parse quota config from metadata/api_callback
        raw_meta = assistant_data.get("api_callback") or assistant_data.get("metadata") or "{}"
        try:
            metadata = json.loads(raw_meta) if isinstance(raw_meta, str) else (raw_meta or {})
        except Exception:
            metadata = {}
        quota = metadata.get("quota", {})
        quota_enabled = bool(quota.get("enabled", False))
        cost_limit_usd = float(quota.get("cost_limit_usd") or 0) or None  # zero is no limit

        tokens = db_manager.get_assistant_token_usage(assistant_id)
        cost_usd = db_manager.get_assistant_cost_usd(assistant_id)
        quota_exceeded = (quota_enabled and cost_limit_usd is not None and cost_usd >= cost_limit_usd
                          and (metadata.get("connector"), metadata.get("llm")) in db_manager.priced_models())

        return {
            "assistant_id": assistant_id,
            "name": assistant_data.get("name", ""),
            "spend_usd": round(cost_usd, 6),
            "tokens": tokens,
            "quota": {
                "enabled": quota_enabled,
                "cost_limit_usd": cost_limit_usd,
            },
            "quota_exceeded": quota_exceeded,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching usage for assistant {assistant_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")

@router.get(
    "/get_assistants",
    tags=["Assistant Management"],
    summary="Get Assistants Proxy",
    description="""Proxy endpoint that retrieves a paginated list of assistants owned by the authenticated user,
including their publication status (merged from the backend).

Example Request with Pagination:
```bash
cURL -X GET 'http://localhost:8000/creator/assistant/get_assistants?limit=5&offset=10' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "assistants": [
    {
      "id": 123,
      "name": "1_My Course Helper",
      "description": "Assists students with course materials.",
      "owner": "creator@example.com",
      "api_callback": null,
      "system_prompt": "You are a helpful assistant...",
      "prompt_template": null,
    
      "RAG_Top_k": 5,
      "RAG_collections": "kb_uuid_1",
      "pre_retrieval_endpoint": null,
      "post_retrieval_endpoint": null,
      "group_id": "group_uuid_abc",
      "group_name": "assistant_123",
      "oauth_consumer_name": "null",
      "published_at": 1678886400,
      "published": true
    },
    {
      "id": 124,
      "name": "1_Draft Helper",
      "description": "Draft assistant.",
      "owner": "creator@example.com",
      "api_callback": null,
      "system_prompt": "Draft instructions...",
      "prompt_template": null,
    
      "RAG_Top_k": 3,
      "RAG_collections": null,
      "pre_retrieval_endpoint": null,
      "post_retrieval_endpoint": null,
      "group_id": null,
      "group_name": null,
      "oauth_consumer_name": null,
      "published_at": null,
      "published": false
    }
  ],
  "total_count": 25
}
```
    """,
    response_model=Union[AssistantListPaginatedResponse, ListPage[AssistantGetResponse]],
    dependencies=[Depends(security)],
    responses={
})
def get_assistants_proxy(
    request: Request,
    auth: AuthContext = Depends(get_auth_context),
    limit: int = Query(10, ge=1, le=100, description="Number of assistants per page"),
    offset: int = Query(0, ge=0, lt=2**63, description="Offset for pagination"),
    search: Optional[str] = Query(None, max_length=256),
    status: Optional[Literal["published", "unpublished"]] = Query(None),
    sort_by: Literal["name", "created_at", "updated_at", "id"] = Query("id"),
    sort_order: Literal["asc", "desc"] = Query("desc"),
    owner: Optional[str] = Query(None, min_length=1, max_length=320, description="Administrator only"),
    organization_id: Optional[int] = Query(None, ge=1, lt=2**63, description="Administrator only"),
    page_info: bool = Query(False, description="Return the standard data, pagination, filters and sort envelope"),
):
    """List the caller's assistants by default, or an explicitly authorized admin scope."""
    from lamb.list_query import page_data
    filters = {"search": search, "status": status, "owner": owner, "organization_id": organization_id}
    admin_scope = owner is not None or organization_id is not None
    if admin_scope:
        if not auth.is_system_admin:
            current_org = auth.organization.get("id")
            if not auth.is_org_admin or not current_org or organization_id not in (None, current_org):
                raise HTTPException(403, detail="Only administrators can filter within their organization.")
            organization_id = current_org
        owner_email = owner.strip() if owner is not None else None
        if owner is not None and (not owner_email or owner_email == "deleted_assistant@owi.com"):
            raise HTTPException(422, detail="Supply an active owner email.")
    else:
        owner_email = auth.user["email"]
        if not owner_email:
            raise HTTPException(403, detail="No Creator account.")
    try:
        assistants, total = db_manager.get_assistants_by_owner_paginated(
            owner=owner_email, limit=limit, offset=offset, organization_id=organization_id,
            search=search, status=status, sort_by=sort_by, sort_order=sort_order, admin_scope=admin_scope,
        )
        mark_team_drafts(db_manager, auth, assistants)
    except Exception as exc:
        logger.exception("Could not load assistants")
        raise HTTPException(500, detail="Could not load assistants.") from exc
    if page_info:
        return page_data(assistants, total, limit, offset, filters, sort_by, sort_order)
    return {"assistants": assistants, "total_count": total}

@router.post(
    "/generate_assistant_description",
    tags=["Assistant Management", "AI Utilities"],
    summary="Generate Assistant Description",
    description="""Generate a description for an assistant using the configured LLM (via OpenAIConnector).
    The request body should contain context about the assistant (e.g., name, instructions).

Example Request Body:
```json
{
  "name": "Math Tutor Bot",
  "instructions": "You are a friendly and patient tutor that helps high school students understand algebra concepts. Explain concepts clearly and provide step-by-step examples."
}
```

Example Success Response:
```json
{
  "description": "A friendly and patient AI Math Tutor designed to help high school students grasp algebra concepts through clear explanations and step-by-step examples.",
  "status": "success"
}
```
Example Error Response:
```json
{
  "detail": "Error generating description: API key not valid, or quota exceeded."
}
```
    """,
    response_model=GenerateDescriptionResponse,
    dependencies=[Depends(security)], # Assuming generation requires knowing the user or some auth
    responses={
})
async def generate_assistant_description(request: Request):
    """
    Generate a description for an assistant using the configured OpenAI model
    """
    try:
        body = await read_object(request)
        description = await openai_connector.generate_assistant_description(body)
        return {
            "description": description,
            "status": "success"
        }
    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(
            f"Error in generate_assistant_description endpoint: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error generating description: {str(e)}"
        )


@router.put(
    "/update_assistant/{assistant_id}",
    tags=["Assistant Management"],
    summary="Update Assistant Proxy",
    description="""Proxy endpoint that forwards assistant update requests to the lamb assistant router.
    The assistant name prefix (creator ID) is handled automatically.

Example Request Body:
```json
{
  "name": "My Updated Course Helper",
  "description": "Updated description.",
  "instructions": "Updated instructions...",
  "RAG_Top_k": 3,
  "RAG_collections": "kb_uuid_1"
}
```

Example Success Response:
```json
{
  "assistant_id": 123,
  "message": "Assistant updated successfully"
  # ... potentially other fields returned by the backend ...
}
```
Example Error Response:
```json
{
  "detail": "Failed to update assistant: Assistant not found"
}
```
    """,
    response_model=AssistantUpdateResponse,
    dependencies=[Depends(security)],
    responses={
})
async def update_assistant_proxy(assistant_id: int, request: Request, auth: AuthContext = Depends(get_auth_context)):
    """
    Update assistant using direct function call to core assistant router
    """
    logger.info(f"Received update request for assistant ID: {assistant_id}")
    try:
        # Get the original request body
        original_body = await assistant_input(request)

        creator_user = auth.user
        logger.info(f"User {creator_user.get('email')} attempting to update assistant {assistant_id}.")

        # Enforce object-level authorization before any mutation (#408).
        # 404 (not 403) when the caller has no access at all, to avoid
        # leaking existence; owner or org-admin required to modify.
        auth.require_assistant_access(assistant_id, level="owner_or_admin")

        # Fetch current assistant to merge with partial updates (#328)
        assistant_service = AssistantService()
        current = assistant_service.get_assistant_by_id(assistant_id)
        if not current:
            raise HTTPException(status_code=404, detail=f"Assistant {assistant_id} not found")

        # Merge: fill in missing fields from current assistant so partial
        # updates don't wipe existing values
        current_metadata_str = current.api_callback or "{}"
        if "api_callback" in original_body and "metadata" not in original_body:
            original_body["metadata"] = original_body["api_callback"]
        merge_defaults = {
            "name": current.name,
            "description": current.description or "",
            "system_prompt": current.system_prompt or "",
            "prompt_template": current.prompt_template or "",
            "RAG_Top_k": current.RAG_Top_k or 3,
            "RAG_collections": current.RAG_collections or "",
            "metadata": current_metadata_str,
            "api_callback": current_metadata_str,
        }
        for key, default_val in merge_defaults.items():
            if key not in original_body:
                original_body[key] = default_val
        # The editor shows the name without its creator ID. Saving must not drop it: published links use the name.
        if original_body["name"] == re.sub(r"^\d+_", "", current.name):
            original_body["name"] = current.name
        for key in ("metadata", "api_callback"):
            if original_body.get(key) is not current_metadata_str:
                original_body[key] = _merge_partial_metadata(current_metadata_str, original_body[key])

        # A changed RAG_collections must resolve against the assistant owner's knowledge bases (#517).
        # An unchanged value is kept, so unrelated edits never fail on a KB that was later unshared.
        if (original_body.get("RAG_collections") or "") != (current.RAG_collections or ""):
            owner = LambDatabaseManager().get_creator_user_by_email(current.owner) or {}
            try:
                original_body["RAG_collections"] = resolve_for_user(
                    original_body.get("RAG_collections", ""), owner.get('id'), owner.get('organization_id'))
            except RagCollectionsError as exc:
                raise HTTPException(status_code=400, detail=str(exc))

        # Ensure defaults before validation (fills missing prompt_processor, connector)
        original_body["metadata"] = _ensure_metadata_defaults(
            original_body.get("metadata", original_body.get("api_callback", "")), current.owner)
        original_body["api_callback"] = original_body["metadata"]

        normalized_metadata, metadata_error = validate_update_plugin_metadata(original_body)
        if metadata_error:
            logger.error(
                f"Rejected update for assistant {assistant_id} due to invalid metadata: {metadata_error}"
            )
            raise HTTPException(status_code=400, detail=metadata_error)

        original_body["metadata"] = normalized_metadata
        original_body["api_callback"] = normalized_metadata

        # Prepare the assistant body (now has all fields — merge complete)
        # Pass the current name as sanitized_prefixed_name to avoid double-prefixing (#328)
        new_body, error = prepare_assistant_body(
            original_body, creator_user,
            sanitized_prefixed_name=original_body.get("name", current.name),
        )
        if error:
            logger.error(f"Error preparing update body for assistant {assistant_id}: {error}")
            raise HTTPException(status_code=400, detail=error)

        # Owner is immutable on update — never derive it from the caller (#408).
        # prepare_assistant_body() sets owner to the calling user (correct for
        # create, an ownership-takeover hole on update); preserve the existing owner.
        new_body["owner"] = current.owner
        frozen = old_material(new_body["api_callback"], new_body.get("RAG_collections"))
        if frozen:
            raise HTTPException(status_code=409, detail=frozen[0])
        from lamb.completions.prompt_filters import check_notepads
        check_notepads(new_body, creator_user, current, include_shared=allows_organization_shares(auth))
        fixed_document.check_saved(new_body["api_callback"], auth, current.owner, current.api_callback)

        # Checked only when the configuration changes, so an unrelated edit never fails
        # on settings saved before these rules existed (#335).
        if rule_inputs(new_body["api_callback"], new_body.get("prompt_template"), new_body.get("RAG_collections")) != \
                rule_inputs(current.api_callback, current.prompt_template, current.RAG_collections):
            problems = config_errors(new_body["api_callback"], new_body.get("prompt_template"), new_body.get("RAG_collections"),
                                     saved_template=(current.prompt_template or '') if rule_inputs(
                                         current.api_callback, current.prompt_template, current.RAG_collections)[1] == 'rubric_rag' else None)
            problems += engine_errors(new_body.get("RAG_collections"), rule_inputs(new_body["api_callback"], "", "")[1])
            if problems:
                raise HTTPException(status_code=400, detail=" ".join(problems))


        # Create a mock request object with the prepared body
        from unittest.mock import Mock

        # Create a mock request with the JSON body
        # The json() method must be async since core function does await request.json()
        mock_request = Mock()
        
        async def async_json():
            return new_body
        
        mock_request.json = async_json

        logger.info(f"Using AssistantService to update assistant {assistant_id}")
        
        # Initialize service
        assistant_service = AssistantService()
        
        # Convert prepared body to Assistant object
        from lamb.lamb_classes import Assistant
        assistant_obj = Assistant(**new_body)
        
        # Update via service layer
        try:
            success = assistant_service.update_assistant(assistant_id, assistant_obj)
        except InvalidAvailability as problem:
            raise HTTPException(400, detail=problem.detail) from problem
        
        if not success:
            raise HTTPException(status_code=404, detail=f"Assistant {assistant_id} not found or update failed")

        logger.info(f"Successfully updated assistant {assistant_id} via service layer.")
        # Construct the response according to the AssistantUpdateResponse model
        return {
            "assistant_id": assistant_id,
            "message": "Assistant updated successfully"
        }

    except HTTPException as he:
        # Log specific HTTP exceptions raised within the proxy logic
        logger.error(f"HTTPException during update for assistant {assistant_id}: Status={he.status_code}, Detail={he.detail}")
        raise he
    except Exception as e:
        logger.exception(f"Unexpected error during update for assistant {assistant_id}: {str(e)}") # Use logger.exception to include traceback
        raise HTTPException(
            status_code=500, detail=f"Internal server error: {str(e)}")


@router.delete(
    "/delete_assistant/{assistant_id}",
    tags=["Assistant Management"],
    summary="Delete Assistant Proxy (Soft Delete)",
    description="""Proxy endpoint that forwards assistant soft-delete requests to the lamb assistant router.
    Verifies ownership or admin privileges before proceeding.

Example Request:
```bash
curl -X DELETE 'http://localhost:9099/creator/assistant/delete_assistant/123' \
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "message": "Assistant soft deleted successfully"
}
```
Example Error Response (Not Found):
```json
{
  "detail": "Assistant not found"
}
```
Example Error Response (Forbidden):
```json
{
  "detail": "User does not have permission to delete this assistant"
}
```
    """,
    response_model=SoftDeleteResponse,
    dependencies=[Depends(security)],
    responses={
        401: {"description": "Invalid authentication"},
        403: {"description": "Permission denied"},
        404: {"description": "Assistant not found"},
        500: {"description": "Internal server error or core API error"}
    }
)
async def delete_assistant_proxy(assistant_id: int, request: Request, auth: AuthContext = Depends(get_auth_context)):
    """
    Proxy endpoint that forwards assistant soft-delete requests to the lamb assistant router.
    Verifies ownership before proceeding.
    """
    logger.info(f"Received soft delete request for assistant ID: {assistant_id}")
    try:
        creator_user = auth.user
        logger.info(f"User {creator_user.get('email')} attempting to soft delete assistant {assistant_id}.")

        # Verify ownership or admin role using AuthContext
        auth.require_assistant_access(assistant_id, level="owner_or_admin")
        logger.info(f"User {creator_user['email']} authorized to delete assistant {assistant_id}.")

        # 3. Call the core soft delete function directly
        logger.info(f"Using AssistantService to soft delete assistant {assistant_id}")
        
        # Initialize service  
        assistant_service = AssistantService()
        
        if getattr(auth, "team", None):
            from lamb.teams.workspace import delete_draft
            return delete_draft(db_manager, auth, assistant_id)

        # Soft delete via service layer
        result = assistant_service.soft_delete_assistant_by_id(assistant_id)

        logger.info(f"Successfully soft deleted assistant {assistant_id} via service layer.")
        # Return the success message
        return result

    except httpx.RequestError as e:
        logger.error(f"HTTPX error forwarding delete request for assistant {assistant_id}: {str(e)}")
        raise HTTPException(
            status_code=502, detail=f"Error communicating with core service: {str(e)}")
    except HTTPException as he:
        # Log specific HTTP exceptions raised within the proxy logic
        logger.error(f"HTTPException during delete for assistant {assistant_id}: Status={he.status_code}, Detail={he.detail}")
        raise he
    except Exception as e:
        logger.exception(f"Unexpected error during delete for assistant {assistant_id}: {str(e)}") # Use logger.exception to include traceback
        raise HTTPException(
            status_code=500, detail=f"Internal server error: {str(e)}")


@router.post("/upload_files", deprecated=True, dependencies=[Depends(get_auth_context)])
async def upload_files():
    raise HTTPException(410, "Use the knowledge base ingestion API for this collection.")


@router.get(
    "/export/{assistant_id}",
    tags=["Assistant Management"],
    summary="Export Assistant Data as JSON",
    description="""Endpoint to export the full data of a specific assistant as a JSON file.
    Verifies ownership before allowing the export.

Example Request:
```bash
cURL -X GET 'http://localhost:8000/creator/assistant/export/123' \\
+-H 'Authorization: Bearer <user_token>'
```

Success Response:
*   Status Code: 200 OK
*   Content-Type: application/json
*   Content-Disposition: attachment; filename="assistant_123_My_Assistant.json"
*   Body: JSON object containing the full assistant data.

Error Responses:
*   401: Invalid authentication
*   404: Assistant not found or access denied
*   500: Internal server error or core API error
    """,
    response_class=JSONResponse, # Specify JSONResponse directly for headers
    dependencies=[Depends(security)],
    responses={
        200: {
            "description": "Assistant data exported successfully",
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object" # Representing the assistant data
                    }
                }
            },
            "headers": {
                "Content-Disposition": {
                    "description": "Specifies the filename for the download",
                    "schema": {"type": "string"}
                }
            }
        },
        401: {"description": "Invalid authentication"},
        404: {"description": "Assistant not found or access denied"},
        500: {"description": "Internal server error or core API error"}
    }
)
async def export_assistant_proxy(assistant_id: int, request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Proxy endpoint to fetch and return assistant data for JSON export."""
    logger.info(f"Received export request for assistant ID: {assistant_id}")
    try:
        creator_user = auth.user

        # Verify ownership (only owners can export)
        auth.require_assistant_access(assistant_id, level="owner")

        # Fetch Assistant Data using service layer
        logger.info(f"Fetching assistant {assistant_id} details via direct call for export.")
        assistant_service = AssistantService()
        assistant_data = assistant_service.get_assistant_with_publication_dict(assistant_id)
        
        if not assistant_data:
            logger.warning(f"Assistant {assistant_id} not found during export.")
            raise HTTPException(status_code=404, detail="Assistant not found")
        
        result = {"assistant": assistant_data}
        assistant_data = result['assistant']

        # 5. Prepare Filename
        raw_name = assistant_data.get('name', 'export').replace(f"{creator_user['id']}_", "") # Remove prefix for filename
        sanitized_name = sanitize_filename(raw_name)
        filename = f"{sanitized_name}.json" if sanitized_name else "assistant_export.json"

        # 6. Return JSONResponse with Headers
        logger.info(f"Exporting assistant {assistant_id} data as '{filename}'")
        # Pretty print the JSON content
        pretty_json_content = json.dumps(assistant_data, indent=4)
        return JSONResponse(
            content=json.loads(pretty_json_content), # Convert back to dict/list for JSONResponse
            media_type="application/json",
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"'
            }
        )

    except httpx.RequestError as e:
        logger.error(f"HTTPX error during export request for assistant {assistant_id}: {str(e)}")
        raise HTTPException(status_code=502, detail=f"Error communicating with core service: {str(e)}")
    except HTTPException as he:
        raise he
    except Exception as e:
        logger.exception(f"Unexpected error during export for assistant {assistant_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


@router.put(
    "/publish/{assistant_id}",
    tags=["Assistant Management"],
    summary="Publish or Unpublish Assistant",
    description="""Updates the publication status of a specific assistant. Requires ownership.
    - Publishing sets the oauth_consumer_name to the assistant's name.
    - Unpublishing removes the publication record or sets oauth_consumer_name to null.

Example Request (Publish):
```bash
cURL -X PUT 'http://localhost:8000/creator/assistant/publish/123' \
-H 'Authorization: Bearer <user_token>' \
-H 'Content-Type: application/json' \
-d '{"publish_status": true}'
```

Example Request (Unpublish):
```bash
cURL -X PUT 'http://localhost:8000/creator/assistant/publish/123' \
-H 'Authorization: Bearer <user_token>' \
-H 'Content-Type: application/json' \
-d '{"publish_status": false}'
```

Example Success Response (Returns full updated assistant data):
```json
{
  "id": 123,
  "name": "1_My_Course_Helper",
  "description": "Assists students...",
  "owner": "creator@example.com",
  "api_callback": null,
  "system_prompt": "...",
  "prompt_template": null,

  "RAG_Top_k": 5,
  "RAG_collections": "kb_uuid_1",
  "group_id": "assistant_123",
  "group_name": "assistant_123",
  "oauth_consumer_name": "1_My_Course_Helper", // Set when published
  "published_at": 1678886400,
  "published": true // Updated based on action
}
```
    """,
    response_model=AssistantGetResponse,
    dependencies=[Depends(security)],
    responses={
        401: {"description": "Invalid authentication"},
        403: {"description": "Permission denied"},
        404: {"description": "Assistant not found"},
        500: {"description": "Internal server error or database error"}
    }
)
async def publish_assistant(assistant_id: int, publish_request: PublishRequest, request: Request, auth: AuthContext = Depends(get_auth_context)):
    """
    Publish or unpublish an assistant by updating its publication record directly in the DB.
    """
    logger.info(f"Received publish request for assistant ID: {assistant_id} with status: {publish_request.publish_status}")
    try:
        creator_user = auth.user
        logger.info(f"User {creator_user.get('email')} attempting to publish/unpublish assistant {assistant_id}.")

        # Verify ownership (only owners can publish/unpublish)
        auth.require_assistant_access(assistant_id, level="owner")

        # Fetch Assistant for publish operation
        assistant = db_manager.get_assistant_by_id(assistant_id)
        if not assistant:
            logger.warning(f"Assistant {assistant_id} not found during publish request.")
            raise HTTPException(status_code=404, detail="Assistant not found")

        # 4. Perform Publish/Unpublish Action
        group_id = f"assistant_{assistant_id}"
        group_name = f"assistant_{assistant_id}"
        success = False

        if publish_request.publish_status:
            # Publish: Set oauth_consumer_name to assistant name
            logger.info(f"Publishing assistant {assistant_id}. Setting oauth_consumer_name to '{assistant.name}'")
            success = db_manager.publish_assistant(
                assistant_id=assistant_id,
                assistant_name=assistant.name,
                assistant_owner=assistant.owner,
                group_id=group_id,
                group_name=group_name,
                oauth_consumer_name=assistant.name # Use assistant name
            )
            if not success:
                 logger.error(f"Database error during publishing assistant {assistant_id}")
                 raise HTTPException(status_code=500, detail="Failed to publish assistant in database")
        else:
            # Unpublish: Call publish_assistant with oauth_consumer_name set to None
            logger.info(f"Unpublishing assistant {assistant_id} by setting oauth_consumer_name to None.")
            success = db_manager.publish_assistant(
                assistant_id=assistant_id,
                assistant_name=assistant.name, # Still need name/owner for potential upsert
                assistant_owner=assistant.owner,
                group_id=group_id,
                group_name=group_name,
                oauth_consumer_name=None # Set to None for unpublishing
            )
            if not success:
                logger.error(f"Database error during unpublishing assistant {assistant_id}")
                raise HTTPException(status_code=500, detail="Failed to unpublish assistant in database")

        # 5. Fetch Updated Assistant Data
        logger.info(f"Fetching updated data for assistant {assistant_id} after publish/unpublish operation.")
        updated_assistant_data = db_manager.get_assistant_by_id_with_publication(assistant_id)

        if not updated_assistant_data:
            logger.error(f"Failed to retrieve assistant {assistant_id} data after update.")
            # This case should ideally not happen if the assistant existed before
            raise HTTPException(status_code=500, detail="Failed to retrieve updated assistant data")

        # Add access metadata so the frontend can adjust UI correctly after publish/unpublish
        updated_assistant_data['is_owner'] = True  # Only owner can publish/unpublish (verified above)
        updated_assistant_data['access_level'] = 'full'
        mark_team_drafts(db_manager, auth, [updated_assistant_data])
        updated_assistant_data['older_lti_link'] = _older_lti_link(assistant_id)

        logger.info(f"Successfully processed publish request for assistant {assistant_id}. Returning updated data.")
        return updated_assistant_data

    except InvalidAvailability as problem:
        raise HTTPException(400, detail=problem.detail) from problem
    except HTTPException as he:
        # Log specific HTTP exceptions raised within the logic
        logger.error(f"HTTPException during publish/unpublish for assistant {assistant_id}: Status={he.status_code}, Detail={he.detail}")
        raise he
    except Exception as e:
        logger.exception(f"Unexpected error during publish/unpublish for assistant {assistant_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


@router.get(
    "/defaults",
    tags=["Assistant Management"],
    summary="Get assistant defaults for current user's organization",
    description="""Returns the organization-scoped assistant_defaults used to seed the assistant form.""",
    dependencies=[Depends(security)]
)
async def get_assistant_defaults_for_current_user(request: Request, auth: AuthContext = Depends(get_auth_context)):
    try:
        # Organization is already loaded in AuthContext
        org_slug = auth.organization.get("slug", "lamb")
        if not org_slug:
            org_slug = "lamb"
            logger.warning(f"No org slug for user {auth.user.get('email')}, defaulting to system org")

        # Use OrganizationService to get defaults
        logger.info(f"Getting assistant defaults for organization {org_slug} via service layer")
        org_service = OrganizationService()
        result = org_service.get_assistant_defaults(org_slug)

        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting assistant defaults: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/organizations/{slug}/assistant-defaults",
    tags=["Assistant Management"],
    summary="Update assistant defaults for an organization",
    description="""Updates the organization-scoped assistant_defaults.""",
    dependencies=[Depends(security)]
)
async def update_organization_assistant_defaults(
    slug: str, request: Request, auth: AuthContext = Depends(get_auth_context)
):
    require_defaults_admin(auth, slug)
    try:
        assistant_defaults = await read_defaults(request, wrapped=True)
        
        # Use OrganizationService to update defaults
        org_service = OrganizationService()
        result = org_service.update_assistant_defaults(slug, assistant_defaults)

        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating assistant defaults: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
