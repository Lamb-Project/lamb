"""
Unified LTI Router

Single LTI endpoint that supports:
- Instructor-configured activities with multiple assistants
- Student launch into configured activities
- Instructor dashboard with usage stats, student log, and chat transcripts
- Identity linking for instructor identification

Session management:
- Instructor flows use LAMB JWTs (via lamb.auth) with lti_type claims
- Students launch directly into the activity module; a chat activity whose teachers can read
  transcripts shows a one-time notice first (modules/chat/notice.py)

Endpoint: POST /lamb/v1/lti/launch
"""

from fastapi import APIRouter, HTTPException, Query, Request
from typing import Annotated
import sqlite3
from starlette.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, JSONResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from lamb import auth as lamb_auth, lti_access
from lamb.lti_activity_manager import LtiActivityManager
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger
from lamb.modules import get_all_modules, get_module
from lamb.modules.setup import module_options, positive_id, selected_assistants
import os
import json
import time
import secrets
from datetime import timedelta
from lamb.modules.base import LTIContext
from lamb.lti13 import is_scoped
from lamb.lti13.store import Store
from lamb.lti13.protocol import browser_response, validate_launch
from lamb.lti13.router import router as lti13_router
from lamb import lti_onboarding, activity_access, lti_problem
from lamb.teams import launch as team_launch, workshop as team_workshop

logger = get_logger(__name__, component="LTI_UNIFIED")

router = APIRouter()
router.include_router(lti13_router)
manager = LtiActivityManager()
db_manager = LambDatabaseManager()

templates = Jinja2Templates(directory=[
    os.path.abspath("lamb/templates"),
])

SESSION_EXPIRED_HTML = "<h2>Session expired.</h2><p>Please click the LTI link in your LMS again.</p>"

# LAMB JWT expiry for LTI instructor sessions
LTI_DASHBOARD_JWT_EXPIRY = timedelta(days=7)
LTI_SETUP_JWT_EXPIRY = timedelta(hours=2)


# =============================================================================
# LAMB JWT helpers for instructor sessions
# =============================================================================


def _create_dashboard_jwt(activity, instructor_user, lms_user_id: str,
                           lms_email: str = "", username: str = "", lms_instance: str = "",
                           launched_at: int = 0) -> str:
    """Issue a LAMB JWT for instructor dashboard access."""
    return lamb_auth.create_token({
        "lti_type": "dashboard",
        "lti_resource_link_id": activity['resource_link_id'],
        "lti_activity_id": activity['id'],
        "lti_user_email": instructor_user['email'],
        "lti_display_name": instructor_user['display_name'],
        "lti_username": username,
        "lti_lms_user_id": lms_user_id,
        "lti_lms_email": lms_email,
        "lti_lms_instance": lms_instance,
        **({"lti_launched_at": int(launched_at)} if launched_at else {}),
    }, expires_delta=LTI_DASHBOARD_JWT_EXPIRY)


def _create_setup_jwt(creator_users, lms_user_id: str, lms_email: str,
                       resource_link_id: str, context_id: str = "",
                       context_title: str = "", lms_instance: str = "",
                       username: str = "", display_name: str = "", launched_at: int = 0) -> str:
    """Issue a LAMB JWT for instructor setup flow."""
    return lamb_auth.create_token({
        "lti_type": "setup",
        "lti_resource_link_id": resource_link_id,
        "lti_context_id": context_id,
        "lti_context_title": context_title,
        "lti_lms_user_id": lms_user_id,
        "lti_lms_email": lms_email,
        "lti_lms_instance": lms_instance,
        "lti_username": username,
        "lti_display_name": display_name,
        **({"lti_launched_at": int(launched_at)} if launched_at else {}),
        "lti_creator_user_ids": [cu['id'] for cu in creator_users],
    }, expires_delta=LTI_SETUP_JWT_EXPIRY)


def _validate_lti_jwt(token: str, expected_type: str) -> dict | None:
    """Decode a LAMB JWT and verify it has the expected lti_type claim."""
    payload = lamb_auth.decode_token(token)
    if not payload:
        return None
    if payload.get("lti_type") != expected_type or not activity_access.valid_activity_session(db_manager, payload):
        return None
    return payload

# =============================================================================

def _get_activity_module(activity):
    """Resolve the ActivityModule for an activity. Raises 500 if not installed."""
    activity_type = activity.get('activity_type', 'chat')
    mod = get_module(activity_type)
    if not mod:
        raise HTTPException(status_code=500, detail=f"Module '{activity_type}' is not installed.")
    return mod


# Keep the original route order and handler imports.
from .lti_routes.launch import (
    router as _launch_router,
    lti_launch as lti_launch,
)
from .lti_routes.setup import (
    router as _setup_router,
    lti_setup_info as lti_setup_info,
    lti_configure_activity as lti_configure_activity,
)
from .lti_routes.creator import (
    router as _creator_router,
    _setup_jwt_from as _setup_jwt_from,
    _teacher_email as _teacher_email,
    _creator_users_for as _creator_users_for,
    _creator_url as _creator_url,
    _onboarding_page as _onboarding_page,
    guest_team as guest_team,
    grading_creator as grading_creator,
    lti_onboarding_add_organization as lti_onboarding_add_organization,
    _code_page_for_launch as _code_page_for_launch,
    lti_onboarding_redeem as lti_onboarding_redeem,
    lti_creator_session as lti_creator_session,
    lti_return_to_activity as lti_return_to_activity,
    lti_reconfigure_activity as lti_reconfigure_activity,
)
from .lti_routes.dashboard import (
    router as _dashboard_router,
    dashboard_team as dashboard_team,
    lti_dashboard_info as lti_dashboard_info,
    lti_dashboard_stats as lti_dashboard_stats,
    lti_dashboard_students as lti_dashboard_students,
    lti_dashboard_chats as lti_dashboard_chats,
    lti_dashboard_export as lti_dashboard_export,
    lti_dashboard_chat_detail as lti_dashboard_chat_detail,
    lti_enter_chat as lti_enter_chat,
    DashboardPage as DashboardPage,
    DashboardPageSize as DashboardPageSize,
)
router.include_router(_launch_router)
router.include_router(_setup_router)
router.include_router(_creator_router)


@router.get("/info")
async def lti_info():
    """Return LTI configuration info for LMS administrators.

    Public and unauthenticated, so it names neither the consumer key nor the secret:
    the system administrator reads both in the administration settings.
    """
    return JSONResponse({
        "name": "LAMB Unified LTI Tool",
        "description": "Single LTI tool for LAMB — instructors configure which assistants are available per activity",
        "launch_url": "/lamb/v1/lti/launch",
        "consumer_key": "(configured by administrator)",
        "consumer_secret": "(configured by administrator)",
        "required_parameters": [
            "oauth_consumer_key",
            "resource_link_id",
            "user_id",
            "roles"
        ],
        "optional_parameters": [
            "lis_person_contact_email_primary",
            "lis_person_name_full",
            "ext_user_username",
            "context_id",
            "context_title"
        ],
        "notes": [
            "Global consumer key/secret — one LTI tool for the entire LAMB instance",
            "Instructors configure assistant selection on first launch",
            "Activities are bound to one organization"
        ]
    })


router.include_router(_dashboard_router)
