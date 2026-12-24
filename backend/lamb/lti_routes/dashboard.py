"""Instructor dashboard, activity records and instructor chat."""

from fastapi import APIRouter, HTTPException, Query, Request
from typing import Annotated
import sqlite3
from starlette.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, JSONResponse, HTMLResponse
from lamb import lti_onboarding, activity_access
from lamb.teams import launch as team_launch

router = APIRouter()


@router.post("/dashboard/team")
async def dashboard_team(request: Request):
    from lamb.lti_router import _validate_lti_jwt, db_manager
    form = await request.form()
    ticket = _validate_lti_jwt(str(form.get("ticket", "")), "dashboard")
    if not ticket:
        raise HTTPException(403, "Open the activity in your course")
    return await run_in_threadpool(team_launch.open_activity_team, db_manager, ticket)


@router.get("/dashboard/info")
async def lti_dashboard_info(request: Request, resource_link_id: str = "", token: str = ""):
    """Return JSON data for the instructor dashboard header."""
    from lamb.lti_router import _validate_lti_jwt, db_manager, manager
    data = _validate_lti_jwt(token, "dashboard")
    if not data:
        return JSONResponse({"detail": "Session expired"}, status_code=403)

    if data.get("lti_resource_link_id") != resource_link_id:
        return JSONResponse({"detail": "Invalid request"}, status_code=400)

    activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)
    if not activity:
        return JSONResponse({"detail": "Activity not found"}, status_code=404)

    team = team_launch.activity_team(db_manager, data)
    is_owner = bool(activity_access.owner_for_payload(db_manager, activity, data))

    org = db_manager.get_organization_by_id(activity['organization_id'])
    org_name = org.get('name', 'Unknown') if org else 'Unknown'

    return JSONResponse({
        **activity_access.context(db_manager, activity),
        "activity_name": activity.get('activity_name', 'LTI Activity'),
        "context_title": activity.get('context_title', ''),
        "org_name": org_name,
        "owner_name": activity.get('owner_name') or activity.get('owner_email'),
        "created_at": activity.get('created_at'),
        "chat_visibility_enabled": bool(activity.get('chat_visibility_enabled')),
        "identify_chat_originator": bool(activity.get("identify_chat_originator")),
        "is_owner": is_owner,
        "can_manage": True,
        "team_name": team["name"] if team else None,
        "creator_access": lti_onboarding.creator_access(db_manager, manager, data),
    })


# =============================================================================
# Dashboard Data API (JSON)
# =============================================================================

@router.get("/dashboard/stats")
async def lti_dashboard_stats(resource_link_id: str = "", token: str = ""):
    """Return dashboard stats as JSON."""
    from lamb.lti_router import _get_activity_module, _validate_lti_jwt, db_manager
    data = _validate_lti_jwt(token, "dashboard")
    if not data:
        raise HTTPException(status_code=403, detail="Invalid token")

    if data.get("lti_resource_link_id") != resource_link_id:
        raise HTTPException(status_code=403, detail="Resource link does not match token")

    activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)
    if not activity:
        raise HTTPException(status_code=404, detail="Activity not found")

    module = _get_activity_module(activity)
    return JSONResponse(module.get_dashboard_stats(activity))


DashboardPage = Annotated[int, Query(ge=1, le=2_147_483_647)]
DashboardPageSize = Annotated[int, Query(ge=1, le=100)]


@router.get("/dashboard/students")
async def lti_dashboard_students(resource_link_id: str = "", token: str = "",
                                  page: DashboardPage = 1, per_page: DashboardPageSize = 20):
    """Return student list as JSON."""
    from lamb.lti_router import _validate_lti_jwt, db_manager, logger, manager
    data = _validate_lti_jwt(token, "dashboard")
    if not data:
        raise HTTPException(status_code=403, detail="Invalid token")

    if data.get("lti_resource_link_id") != resource_link_id:
        raise HTTPException(status_code=403, detail="Resource link does not match token")

    activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)
    if not activity:
        raise HTTPException(status_code=404, detail="Activity not found")

    include_names = activity.get("activity_type", "chat") != "chat" or bool(activity.get("identify_chat_originator"))
    try:
        result = await run_in_threadpool(
            manager.get_dashboard_students, activity['id'], page, per_page, include_names=include_names
        )
    except sqlite3.Error as exc:
        logger.warning("Student access log unavailable for activity %s", activity['id'])
        raise HTTPException(status_code=503, detail="Student access log unavailable") from exc
    return JSONResponse(result)


@router.get("/dashboard/chats")
async def lti_dashboard_chats(resource_link_id: str = "", token: str = "",
                               assistant_id: int = None,
                               page: DashboardPage = 1, per_page: DashboardPageSize = 20):
    """Return chat list as JSON. Requires chat_visibility enabled."""
    from lamb.lti_router import _get_activity_module, _validate_lti_jwt, db_manager
    data = _validate_lti_jwt(token, "dashboard")
    if not data:
        raise HTTPException(status_code=403, detail="Invalid token")

    if data.get("lti_resource_link_id") != resource_link_id:
        raise HTTPException(status_code=403, detail="Resource link does not match token")

    activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)
    if not activity:
        raise HTTPException(status_code=404, detail="Activity not found")

    # Teachers of the activity always read its conversations.

    module = _get_activity_module(activity)
    return JSONResponse(module.get_dashboard_chats(activity, assistant_id, page, per_page))


@router.get("/dashboard/chats/export", summary="Download this activity's conversations as CSV")
def lti_dashboard_export(resource_link_id: str = "", token: str = "", assistant_id: int = None):
    from lamb.lti_router import _validate_lti_jwt, db_manager
    from lamb.modules.chat.service import export_dashboard_chats

    data = _validate_lti_jwt(token, "dashboard")
    if not data or data.get("lti_resource_link_id") != resource_link_id:
        raise HTTPException(403, "Invalid dashboard token for this link")
    activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)
    if not activity:
        raise HTTPException(404, "Activity not found")
    if (activity.get("activity_type") != "chat" or activity.get("status") != "active"
            or activity["id"] != data.get("lti_activity_id") or not activity.get("chat_visibility_enabled")):
        raise HTTPException(403, "This activity does not allow chat export")
    if not data.get("lti_lms_user_id"):
        raise HTTPException(403, "Open the activity from your course again")
    return export_dashboard_chats(db_manager, activity, data, assistant_id)


@router.get("/dashboard/chats/{chat_id}")
async def lti_dashboard_chat_detail(chat_id: str, resource_link_id: str = "",
                                     token: str = ""):
    """Return a single chat transcript as JSON. Requires chat_visibility enabled."""
    from lamb.lti_router import _get_activity_module, _validate_lti_jwt, db_manager
    data = _validate_lti_jwt(token, "dashboard")
    if not data:
        raise HTTPException(status_code=403, detail="Invalid token")

    if data.get("lti_resource_link_id") != resource_link_id:
        raise HTTPException(status_code=403, detail="Resource link does not match token")

    activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)
    if not activity:
        raise HTTPException(status_code=404, detail="Activity not found")

    # Teachers of the activity always read its conversations.

    module = _get_activity_module(activity)
    detail = module.get_dashboard_chat_detail(activity, chat_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Chat not found")

    return JSONResponse(detail)


# =============================================================================
# Instructor -> Activity (Enter Chat)
# =============================================================================

@router.get("/enter-chat")
async def lti_enter_chat(request: Request, resource_link_id: str = "", token: str = ""):
    """
    Enter the activity as an instructor, retaining a way back to its dashboard.
    """
    from lamb.lti_router import SESSION_EXPIRED_HTML, _get_activity_module, _validate_lti_jwt, db_manager
    data = _validate_lti_jwt(token, "dashboard")
    if not data:
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)

    if data.get("lti_resource_link_id") != resource_link_id:
        return HTMLResponse("<h2>Invalid request.</h2>", status_code=403)

    activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)
    if not activity:
        return HTMLResponse("<h2>Activity not found.</h2>", status_code=404)

    display_name = data.get("lti_display_name", "Instructor")
    lms_user_id = data.get("lti_lms_user_id", "")
    username = data.get("lti_username", lms_user_id)

    module = _get_activity_module(activity)
    # The chat keeps the way back to this dashboard for the teacher.
    extra = {}
    if (activity.get("activity_type") or "chat") == "chat":
        from lamb.modules.chat.student import in_frame
        extra = {"back": data, "embedded": in_frame(request)}
    redirect_url = await run_in_threadpool(
        module.launch_user,
        activity=activity,
        username=username,
        display_name=display_name,
        lms_user_id=lms_user_id,
        is_instructor=True,
        **extra,
    )

    if isinstance(redirect_url, (HTMLResponse, RedirectResponse)):
        return redirect_url
    if not redirect_url:
        return HTMLResponse("<h2>Error</h2><p>Failed to access chat. Please try again.</p>", status_code=500)

    return RedirectResponse(url=redirect_url, status_code=303)
