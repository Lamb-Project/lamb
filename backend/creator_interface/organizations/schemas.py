"""Request and response models for school administration."""

from pydantic import BaseModel, Field, StrictBool
from typing import List, Dict, Any, Optional, Literal
from lamb.completions import ollama_context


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
    # The news API has an ErrorResponse too. Keep this component's qualified
    # name stable for clients that generate bindings from the public schema.
    __module__ = "creator_interface.organization_router"
    detail: str


class UpdateMemberRole(BaseModel):
    role: str = Field(..., description="New role for the user: 'admin' or 'member'")


class MigrationValidateRequest(BaseModel):
    target_organization_slug: str = Field(..., description="Target organization slug")


class MigrationPublicationPolicy(BaseModel):
    destination_limit: int = Field(strict=True, ge=0)
    source_overrides: int = Field(strict=True, ge=0)


class MigrationRequest(BaseModel):
    publication_policy: Optional[MigrationPublicationPolicy] = Field(
        default=None, description="Publication limits shown at preview. Recheck them when the administrator confirms.")
    target_organization_slug: str = Field(..., description="Target organization slug")
    conflict_strategy: Literal["rename", "skip", "fail"] = Field(default="rename", description="Conflict resolution strategy: 'rename', 'skip', or 'fail'")
    preserve_admin_roles: StrictBool = Field(default=False, description="Keep old organization admins as admins in target organization")
    delete_source: StrictBool = Field(default=False, description="Retire the source only if all records moved. Any retained records cancel the transfer.")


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


class OrgAdminApiAccessSettings(BaseModel):
    api_access: bool = Field(..., description="Allow creators of this organization to create personal API keys (#519)")


class AdminKeyBody(BaseModel):
    label: Optional[str] = Field(None, max_length=100)
    assistant_ids: List[int] = Field(..., min_length=1, max_length=200)
    expires_in_days: int = Field(..., ge=1, le=365, description="An administrator's key always expires")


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


class KbEmbeddingsConfigUpdate(BaseModel):
    """Schema for updating KB server embeddings configuration"""
    vendor: Optional[str] = Field(None, description="Embeddings vendor")
    model: Optional[str] = Field(None, description="Model name")
    api_endpoint: Optional[str] = Field(None, description="API endpoint URL")
    apikey: Optional[str] = Field(None, description="API key for the embeddings service")
    apply_to_all_kb: Optional[bool] = Field(False, description="Apply this API key to all existing KB collections")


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


class SystemStatsResponse(BaseModel):
    users: Dict[str, int] = Field(..., description="User statistics")
    organizations: Dict[str, int] = Field(..., description="Organization statistics")
    assistants: Dict[str, int] = Field(..., description="Assistant statistics")
    knowledge_bases: Dict[str, int] = Field(..., description="Knowledge base statistics")
    rubrics: Dict[str, int] = Field(..., description="Rubric statistics")
    templates: Dict[str, int] = Field(..., description="Prompt template statistics")


class QuotaUpdate(BaseModel):
    enabled: bool = Field(..., description="Whether quota enforcement is active")
    cost_limit_usd: Optional[float] = Field(None, description="Spending cap in USD (omit or null for no limit)")
    alert_thresholds: Optional[List[float]] = Field(None, description="List of alert percentages (e.g., [50, 80])")
