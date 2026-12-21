"""Assemble the Creator routes. Keep the existing public imports and school settings."""

from contextlib import closing as closing
from lamb.moodle.connection import public_user_config as public_user_config
from .chats_router import router as chats_router
from .personal_files_router import router as personal_files_router
from .transcription_router import router as transcription_router
from .library_router import router as library_router
from .analytics_router import router as analytics_router
from .prompt_templates_router import router as prompt_templates_router
from .notepads_router import router as notepads_router
from .evaluaitor_router import router as evaluaitor_router
from lamb.aac.router import router as aac_router
from lamb.services.test_router import router as test_router
from .learning_assistant_proxy import router as learning_assistant_proxy_router
from .organization_router import router as organization_router
from .publication_quotas_router import router as publication_quotas_router
from .teams_router import router as teams_router
from .team_access import team_request
from lamb.teams import team_owner as team_owner
from lamb.publication_quotas import profile as publication_profile  # noqa: F401 (public alias)
from .lti_onboarding_router import router as lti_onboarding_router
from fastapi import (
    APIRouter,
    Query as Query,
    Request as Request,
    Form as Form,
    HTTPException as HTTPException,
    File as File,
    UploadFile as UploadFile,
    Depends,
    BackgroundTasks as BackgroundTasks,
)
from fastapi.security import (
    HTTPBearer as HTTPBearer,
    HTTPAuthorizationCredentials as HTTPAuthorizationCredentials,
)
from starlette.concurrency import run_in_threadpool as run_in_threadpool
from fastapi.responses import JSONResponse as JSONResponse, Response as Response
from pathlib import Path
import gettext
import os
import httpx as httpx
from dotenv import load_dotenv
from typing import Optional as Optional, List as List, Literal as Literal
from creator_interface.list_page import ListPage as ListPage
from .user_creator import UserCreatorManager as UserCreatorManager
from lamb.database_manager import LambDatabaseManager
from .assistant_router import router as assistant_router
from .api_keys_router import router as api_keys_router
from .takeover_router import router as takeover_router
from .knowledges_router import router as knowledges_router
from creator_interface.request_data import (
    bulk_user_ids as bulk_user_ids,
    positive_id as positive_id,
    read_object as read_object,
)
from lamb.auth_context import AuthContext as AuthContext, get_auth_context as get_auth_context
from pydantic import BaseModel as BaseModel, EmailStr as EmailStr, StrictInt as StrictInt
from lamb.services.assistant_share_store import SharingConflict as SharingConflict
from lamb.logging_config import get_logger as get_logger
import time as time
import asyncio
from .accounts.common import logger as logger, security as security
from .accounts.schemas import (
    LoginRequest as LoginRequest,
    LoginSuccessResponse as LoginSuccessResponse,
    LoginErrorResponse as LoginErrorResponse,
    SignupRequest as SignupRequest,
    SignupSuccessResponse as SignupSuccessResponse,
    SignupErrorResponse as SignupErrorResponse,
    UserResponse as UserResponse,
    ListUsersResponse as ListUsersResponse,
    CreateUserAdminRequest as CreateUserAdminRequest,
    CreateUserAdminResponse as CreateUserAdminResponse,
    UpdatePasswordAdminRequest as UpdatePasswordAdminRequest,
    UpdatePasswordAdminResponse as UpdatePasswordAdminResponse,
    FileInfo as FileInfo,
    ListFilesResponse as ListFilesResponse,
    UploadFileResponse as UploadFileResponse,
    DeleteFileResponse as DeleteFileResponse,
    LambHelperRequest as LambHelperRequest,
    LambHelperResponse as LambHelperResponse,
    EmailRoleUpdateRequest as EmailRoleUpdateRequest,
    EmailRoleUpdateResponse as EmailRoleUpdateResponse,
    RoleUpdateRequest as RoleUpdateRequest,
    RoleUpdateResponse as RoleUpdateResponse,
    CurrentUserResponse as CurrentUserResponse,
    ErrorResponse as ErrorResponse,
    NewsResponse as NewsResponse,
    UpdateSharesRequest as UpdateSharesRequest,
    ShareUserResponse as ShareUserResponse,
    OrganizationUserResponse as OrganizationUserResponse,
    SharingPermissionResponse as SharingPermissionResponse,
    AdminUserPage as AdminUserPage,
    QuestionRequest as QuestionRequest,
    EmailRoleUpdate as EmailRoleUpdate,
)
from .accounts.news_cache import (
    router as _news_cache_router,
    get_cache_file_path as get_cache_file_path,
    get_cache_timestamp_path as get_cache_timestamp_path,
    read_from_cache as read_from_cache,
    get_cache_age as get_cache_age,
    is_cache_fresh as is_cache_fresh,
    write_to_cache as write_to_cache,
    fetch_and_cache_news as fetch_and_cache_news,
    refresh_news_cache_background as refresh_news_cache_background,
    get_news as get_news,
)
from .accounts.auth import (
    router as _auth_router,
    registration as _registration_router,
    login as login,
    get_current_profile as get_current_profile,
    _lti_organizations as _lti_organizations,
    switch_lti_organization as switch_lti_organization,
    signup as signup,
)
from .accounts.directory import (
    router as _directory_router,
    paged_admin_users as paged_admin_users,
    list_users as list_users,
)
from .accounts.users_admin import (
    router as _provisioning_router,
    accounts as _account_changes,
    create_user_admin as create_user_admin,
    update_user_password_admin as update_user_password_admin,
    update_user_role_by_email as update_user_role_by_email,
    update_user_role_admin as update_user_role_admin,
    _save_creator_role as _save_creator_role,
    update_user_status_admin as update_user_status_admin,
    delete_user_admin as delete_user_admin,
    check_user_dependencies_admin as check_user_dependencies_admin,
)
from .accounts.access import (
    router as _access_router,
    disable_user as disable_user,
    enable_user as enable_user,
    disable_users_bulk as disable_users_bulk,
    enable_users_bulk as enable_users_bulk,
)
from .accounts.files import (
    router as _files_router,
    list_user_files as list_user_files,
    upload_file as upload_file,
    delete_file as delete_file,
)
from .accounts.profile_sharing import (
    router as _profile_router,
    sharing as _sharing_router,
    get_current_user as get_current_user,
    get_own_profile as get_own_profile,
    get_shared_assistants as get_shared_assistants,
    check_sharing_permission_endpoint as check_sharing_permission_endpoint,
    get_organization_users_endpoint as get_organization_users_endpoint,
    get_assistant_shares_endpoint as get_assistant_shares_endpoint,
    update_assistant_shares_endpoint as update_assistant_shares_endpoint,
    update_user_sharing_permission_endpoint as update_user_sharing_permission_endpoint,
)

# Load environment variables
load_dotenv()

# Get environment variables
SIGNUP_ENABLED = os.getenv('SIGNUP_ENABLED', 'false').lower() == 'true'
SIGNUP_SECRET_KEY = os.getenv('SIGNUP_SECRET_KEY')
LAMB_NEWS_HOME = os.getenv('LAMB_NEWS_HOME', 'https://lamb-project.org/news/')
LAMB_NEWS_DEFAULT_LANG = os.getenv('LAMB_NEWS_DEFAULT_LANG', 'en')

# Cache configuration
NEWS_CACHE_DIR = Path(__file__).parent.parent / 'static' / 'cache' / 'news'
NEWS_CACHE_TIMEOUT = 5.0  # Timeout in seconds for fetching from origin
NEWS_CACHE_REFRESH_INTERVAL = 3600  # Refresh cache every hour (in seconds)
# Supported languages for news
NEWS_SUPPORTED_LANGUAGES = ['en', 'es', 'ca', 'eu']

# Note: LAMB_WEB_HOST, LAMB_BACKEND_HOST, and LAMB_BEARER_TOKEN are configured in config.py
# Other modules import from config module instead of reading these directly

# Initialize managers
db_manager = LambDatabaseManager()


# Set up the router
router = APIRouter(dependencies=[Depends(team_request)])

# Background task state
_news_refresh_task = None

async def start_news_cache_refresh_loop():
    """Start the background task loop to refresh news cache hourly."""
    global _news_refresh_task
    if _news_refresh_task is not None:
        logger.warning("News cache refresh loop already running")
        return

    async def refresh_loop():
        """Periodically refresh the news cache."""
        logger.info("News cache refresh loop started")
        # Initial cache population
        await refresh_news_cache_background()

        # Periodic refresh
        while True:
            try:
                await asyncio.sleep(NEWS_CACHE_REFRESH_INTERVAL)
                await refresh_news_cache_background()
            except asyncio.CancelledError:
                logger.info("News cache refresh loop cancelled")
                break
            except Exception as e:
                logger.error(f"Error in news cache refresh loop: {e}")
                # Continue despite errors

    _news_refresh_task = asyncio.create_task(refresh_loop())
    logger.info("News cache refresh task created")


async def stop_news_cache_refresh_loop():
    """Stop the background news cache refresh loop."""
    global _news_refresh_task
    if _news_refresh_task is not None:
        _news_refresh_task.cancel()
        try:
            await _news_refresh_task
        except asyncio.CancelledError:
            pass
        _news_refresh_task = None
        logger.info("News cache refresh loop stopped")

# Include the assistant router
router.include_router(assistant_router, prefix="/assistant")
router.include_router(personal_files_router, prefix="/files")
router.include_router(transcription_router, prefix="/transcription")

# Include the creator API keys router
router.include_router(api_keys_router, prefix="/api-keys")

# Administrators acting as a creator (#523)
router.include_router(takeover_router)

# Include the knowledges router
router.include_router(knowledges_router, prefix="/knowledgebases")

# Include the organization management router
router.include_router(organization_router, prefix="/admin")
router.include_router(publication_quotas_router, prefix="/admin")
router.include_router(teams_router)
# Creator codes for instructors who arrive by LTI without an account (#562)
router.include_router(lti_onboarding_router, prefix="/admin")

# Include the learning assistant proxy router
router.include_router(learning_assistant_proxy_router)

# Include the evaluaitor router
router.include_router(evaluaitor_router, prefix="/rubrics")

# Include the prompt templates router
router.include_router(prompt_templates_router, prefix="/prompt-templates")
router.include_router(notepads_router, prefix="/notepads")

# Include the analytics router
router.include_router(analytics_router, prefix="/analytics")

from creator_interface.activities_router import router as activities_router
router.include_router(activities_router, prefix="/activities")

# Include the chats router for internal chat persistence
router.include_router(chats_router, prefix="/chats")

# Include the AAC (Agent-Assisted Creator) router
router.include_router(aac_router)

# Include the test scenarios and evaluation router
router.include_router(test_router)

router.include_router(library_router, prefix="/libraries")


@router.get("/config/ingestion")
async def get_ingestion_config():
    """Get ingestion configuration values.

    Returns configuration such as:
    - refresh_rate: How often (in seconds) the frontend should poll job status

    Returns:
        Dictionary with configuration values
    """
    return {
        "refresh_rate": int(os.getenv("INGESTION_JOB_REFRESH_RATE", "3"))
    }


# Set up translations
LOCALE_DIR = Path(__file__).parent / "locales"

# Create a fallback translation
fallback = gettext.NullTranslations()
STATIC_DIR = Path(__file__).parent.parent / 'static' / 'public'

# Keep the registration order and apply team_request exactly once on the parent.
router.include_router(_auth_router)
router.include_router(_directory_router)
router.include_router(_registration_router)
router.include_router(_provisioning_router)
router.include_router(_access_router)
router.include_router(_files_router)
router.include_router(_account_changes)
router.include_router(_profile_router)
router.include_router(_news_cache_router)
router.include_router(_sharing_router)

# Per-creator Moodle credentials are managed outside AAC messages.
from lamb.moodle.router import router as moodle_router
router.include_router(moodle_router)
from lamb.storage_router import router as storage_router
router.include_router(storage_router)
