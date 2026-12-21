"""Public organization router and compatibility imports for installed schools."""

import sqlite3 as sqlite3
from starlette.concurrency import run_in_threadpool as run_in_threadpool
from starlette.responses import Response as Response
from lamb.services.assistant_usage import (
    add_profile_usage as add_profile_usage,
    assistant_usage as assistant_usage,
)
from lamb.teams import team_owner as team_owner
from lamb.moodle.connection import public_user_config as public_user_config
from fastapi import (
    APIRouter,
    HTTPException as HTTPException,
    Depends as Depends,
    Query as Query,
    Request as Request,
)
from fastapi.security import HTTPBearer as HTTPBearer
from pydantic import BaseModel as BaseModel, Field as Field, StrictBool as StrictBool
from typing import List as List, Dict as Dict, Any as Any, Optional as Optional, Literal as Literal
import httpx as httpx
import json as json
import time as time
from datetime import datetime as datetime
from creator_interface.request_data import (
    invalid as invalid,
    read_object as read_object,
    text_fields as text_fields,
)
from lamb.auth_context import (
    AuthContext as AuthContext,
    get_auth_context as get_auth_context,
    _build_auth_context as _build_auth_context,
)
import config
from lamb.database_manager import LambDatabaseManager
from lamb.organization_migration import MigrationConflict as MigrationConflict
from lamb.logging_config import get_logger as get_logger
from lamb.completions import ollama_context as ollama_context
from lamb.services import OrganizationService as OrganizationService
from creator_interface.assistant_defaults import (
    read_defaults as read_defaults,
    require_defaults_admin as require_defaults_admin,
)
from schemas import BulkUserActionRequest as BulkUserActionRequest
from . import image_settings as image_settings
from lamb.attachment_rules import site_ceiling as site_ceiling
from lamb.completions import image_access as image_access
from creator_interface.creator_move_router import router as creator_move_router
from .organizations.common import logger as logger, security as security
from .organizations import (
    agent as _agent,
    assistants_access as _assistants_access,
    configuration as _configuration,
    media as _media,
    moves as _moves,
    orgs as _orgs,
    services as _services,
    settings_api as _settings_api,
    settings_kb as _settings_kb,
    settings_lti as _settings_lti,
    settings_misc as _settings_misc,
    stats as _stats,
    users as _users,
)
from .organizations.authz import (
    get_user_organization_admin_info as get_user_organization_admin_info,
    is_organization_admin as is_organization_admin,
    verify_organization_admin_access as verify_organization_admin_access,
    is_protected_from as is_protected_from,
    refuse_system_administrator_target as refuse_system_administrator_target,
    verify_admin_access as verify_admin_access,
    _settings_admin as _settings_admin,
    _agent_settings_admin as _agent_settings_admin,
)
from .organizations.views import (
    _CONFIGURED_FLAGS as _CONFIGURED_FLAGS,
    _PRIVATE_CONFIG_FIELDS as _PRIVATE_CONFIG_FIELDS,
    sanitize_org_config as sanitize_org_config,
    _MODEL_SELECTION as _MODEL_SELECTION,
    _PROVIDER_EXPORT as _PROVIDER_EXPORT,
    _KB_EXPORT as _KB_EXPORT,
    _ORGANIZATION_EXPORT as _ORGANIZATION_EXPORT,
    _SETUP_EXPORT as _SETUP_EXPORT,
    _export_fields as _export_fields,
    export_org_config as export_org_config,
    sanitize_organization as sanitize_organization,
    sanitize_organizations_list as sanitize_organizations_list,
)
from .organizations.settings_kb import (
    _kb_token as _kb_token,
    get_kb_settings as get_kb_settings,
    test_kb_connection as test_kb_connection,
    update_kb_settings as update_kb_settings,
    get_kb_embeddings_config as get_kb_embeddings_config,
    update_kb_embeddings_config as update_kb_embeddings_config,
)
from .organizations.orgs import (
    list_organizations_for_users as list_organizations_for_users,
    list_system_org_users as list_system_org_users,
    list_organizations as list_organizations,
    create_organization as create_organization,
    create_organization_enhanced as create_organization_enhanced,
    update_member_role as update_member_role,
    get_organization as get_organization,
    update_organization as update_organization,
    delete_organization as delete_organization,
)
from .organizations.moves import (
    validate_organization_migration as validate_organization_migration,
    migrate_organization as migrate_organization,
)
from .organizations.configuration import (
    get_organization_config as get_organization_config,
    update_organization_config as update_organization_config,
    get_organization_usage as get_organization_usage,
    export_organization as export_organization,
    sync_system_organization as sync_system_organization,
)
from .organizations.stats import (
    get_organization_dashboard as get_organization_dashboard,
    get_system_stats as get_system_stats,
    get_user_profile as get_user_profile,
    get_cost_overview as get_cost_overview,
    update_assistant_quota as update_assistant_quota,
)
from .organizations.users import (
    list_organization_users as list_organization_users,
    create_organization_user as create_organization_user,
    update_organization_user as update_organization_user,
    change_user_password as change_user_password,
    delete_organization_user as delete_organization_user,
    org_admin_bulk_enable_users as org_admin_bulk_enable_users,
    org_admin_bulk_disable_users as org_admin_bulk_disable_users,
)
from .organizations.settings_misc import (
    get_signup_settings as get_signup_settings,
    update_signup_settings as update_signup_settings,
    get_api_access_settings as get_api_access_settings,
    update_api_access_settings as update_api_access_settings,
)
from .organizations.services import (
    organization_service_log as organization_service_log,
    site_service_log as site_service_log,
    _admin_key_view as _admin_key_view,
    list_admin_keys as list_admin_keys,
    issue_admin_key as issue_admin_key,
    revoke_admin_key as revoke_admin_key,
)
from .organizations.media import (
    get_image_settings as get_image_settings,
    set_image_settings as set_image_settings,
    set_creator_image_access as set_creator_image_access,
    _media_view as _media_view,
    get_library_plugins as get_library_plugins,
    get_media_settings as get_media_settings,
    update_media_settings as update_media_settings,
    update_site_media_settings as update_site_media_settings,
)
from .organizations.settings_api import (
    get_api_settings as get_api_settings,
    _apply_provider_models as _apply_provider_models,
    update_api_settings as update_api_settings,
)
from .organizations.settings_lti import (
    get_lti_creator_settings as get_lti_creator_settings,
    update_lti_creator_settings as update_lti_creator_settings,
    delete_lti_creator_settings as delete_lti_creator_settings,
    get_lti_global_config as get_lti_global_config,
    update_lti_global_config as update_lti_global_config,
    list_lti_activities as list_lti_activities,
    update_lti_activity as update_lti_activity,
)
from .organizations.assistants_access import (
    list_organization_assistants as list_organization_assistants,
    get_assistant_access as get_assistant_access,
    update_assistant_access as update_assistant_access,
    get_organization_assistant_defaults as get_organization_assistant_defaults,
    update_organization_assistant_defaults as update_organization_assistant_defaults,
)
from .organizations.agent import (
    get_agent_settings as get_agent_settings,
    update_agent_settings as update_agent_settings,
    get_moodle_settings as get_moodle_settings,
    update_moodle_settings as update_moodle_settings,
    _token_dealer_proxy_models as _token_dealer_proxy_models,
    _token_dealer_response as _token_dealer_response,
    get_token_dealer_settings as get_token_dealer_settings,
    update_token_dealer_settings as update_token_dealer_settings,
    get_token_dealer_usage as get_token_dealer_usage,
)
from .organizations.schemas import (
    OrganizationCreate as OrganizationCreate,
    OrganizationCreateEnhanced as OrganizationCreateEnhanced,
    SystemOrgUser as SystemOrgUser,
    OrganizationUpdate as OrganizationUpdate,
    OrganizationResponse as OrganizationResponse,
    UserWithRole as UserWithRole,
    OrganizationUsage as OrganizationUsage,
    ErrorResponse as ErrorResponse,
    UpdateMemberRole as UpdateMemberRole,
    MigrationValidateRequest as MigrationValidateRequest,
    MigrationPublicationPolicy as MigrationPublicationPolicy,
    MigrationRequest as MigrationRequest,
    OrgAdminUserCreate as OrgAdminUserCreate,
    OrgAdminUserUpdate as OrgAdminUserUpdate,
    OrgAdminPasswordChange as OrgAdminPasswordChange,
    OrgAdminSignupSettings as OrgAdminSignupSettings,
    OrgAdminApiSettings as OrgAdminApiSettings,
    OrgAdminKBSettings as OrgAdminKBSettings,
    KBTestRequest as KBTestRequest,
    OrgUserResponse as OrgUserResponse,
    OrgAdminApiAccessSettings as OrgAdminApiAccessSettings,
    AdminKeyBody as AdminKeyBody,
    OrgMediaSettings as OrgMediaSettings,
    SiteMediaSettings as SiteMediaSettings,
    KbEmbeddingsConfigUpdate as KbEmbeddingsConfigUpdate,
    LtiCreatorKeySettings as LtiCreatorKeySettings,
    LtiCreatorKeyResponse as LtiCreatorKeyResponse,
    AssistantAccessUpdate as AssistantAccessUpdate,
    AssistantListItem as AssistantListItem,
    AssistantAccessInfo as AssistantAccessInfo,
    AssistantUsageItem as AssistantUsageItem,
    AssistantUsageList as AssistantUsageList,
    SystemStatsResponse as SystemStatsResponse,
    QuotaUpdate as QuotaUpdate,
)

# Retain the public application settings and the existing request dependency.
db_manager = LambDatabaseManager()
PIPELINES_HOST = config.LAMB_BACKEND_HOST
LAMB_BEARER_TOKEN = config.LAMB_BEARER_TOKEN

# Preserve the original registration order, including routes interleaved across modules.
router = APIRouter()
router.include_router(creator_move_router)
router.include_router(_orgs.router)
router.include_router(_moves.router)
router.include_router(_configuration.router)
router.include_router(_stats.dashboard)
router.include_router(_users.router)
router.include_router(_settings_misc.router)
router.include_router(_services.router)
router.include_router(_media.router)
router.include_router(_settings_api.router)
router.include_router(_settings_kb.router)
router.include_router(_settings_lti.creator)
router.include_router(_assistants_access.router)
router.include_router(_stats.router)
router.include_router(_settings_lti.router)
router.include_router(_stats.costs)
router.include_router(_agent.router)
