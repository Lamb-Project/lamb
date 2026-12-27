"""Creator onboarding, Team access, return and reconfiguration."""

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, JSONResponse, HTMLResponse
from lamb.modules.base import LTIContext
from lamb.lti13 import is_scoped
from lamb import lti_onboarding, activity_access
from lamb.teams import launch as team_launch, workshop as team_workshop

router = APIRouter()


def _setup_jwt_from(claims: dict, creator_users) -> str:
    """A setup token for the same launch as `claims` (a ticket, a setup token or a return token)."""
    from lamb.lti_router import _create_setup_jwt
    return _create_setup_jwt(
        creator_users=creator_users, lms_user_id=claims["lti_lms_user_id"], lms_email=claims.get("lti_lms_email", ""),
        resource_link_id=claims["lti_resource_link_id"], context_id=claims.get("lti_context_id", ""),
        context_title=claims.get("lti_context_title", ""), lms_instance=claims.get("lti_lms_instance", ""),
        username=claims.get("lti_username", ""), display_name=claims.get("lti_display_name", ""),
        launched_at=lti_onboarding.launched_at(claims) or 0)


def _teacher_email(claims: dict, creator_users, organization_id: int) -> str:
    """The email that identifies the teacher to a module: the one the LMS sends (allowances follow
    it), else the email of the teacher's account in that organization."""
    lms_email = (claims.get("lti_lms_email") or "").strip().lower()
    if lms_email:
        return lms_email
    return next((cu.get("user_email") or "" for cu in creator_users if cu.get("organization_id") == organization_id), "")


def _creator_users_for(claims: dict):
    """The instructor's LTI creator accounts, identified from the LMS user and instance a launch
    token carries (a ticket, a setup, dashboard or return token). Read again each time: an
    organization just added is there, a disabled account is not."""
    from lamb.lti_router import manager
    try:
        found = manager.identify_instructor(lms_user_id=claims.get("lti_lms_user_id") or "",
                                            lms_instance=claims.get("lti_lms_instance") or "")
    except ValueError:
        found = []
    return [{"id": cu["id"], "organization_id": cu["organization_id"],
             "user_email": cu["user_email"], "user_name": cu["user_name"]} for cu in found]


def _creator_url(request: Request, claims: dict, creator_user_id: int):
    """Address of LAMB Creator for one of the instructor's LTI creator accounts, with the way back
    to the activity; None when that account may not be entered from this launch."""
    from lamb.lti_router import db_manager, manager
    session = lti_onboarding.creator_session(db_manager, manager, claims, creator_user_id)
    if not session:
        return None
    return f"{manager.get_public_base_url(request)}/assistants?token={session}&activity={lti_onboarding.issue_return(claims)}"


def _onboarding_page(request: Request, ticket_token: str, reason: str = "", organization=None, status_code: int = 200):
    """Render the page a verified instructor launch returns when LAMB has no account for the instructor,
    and the same page when an instructor adds an organization."""
    from lamb.lti_router import SESSION_EXPIRED_HTML, db_manager, templates
    ticket = lti_onboarding.read_ticket(ticket_token)
    if not ticket:
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
    try:
        allowed = lti_onboarding.allowed_organizations(db_manager, ticket)
        accounts = _creator_users_for(ticket)
        can_go_back = accounts or team_workshop.co_owned(db_manager, ticket)
    except ValueError:
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
    back_url = ""
    if can_go_back:
        # Already a creator somewhere, or co-owner of a Team: there is a setup page to return to.
        back_url = f"/m/chat/setup?token={_setup_jwt_from(ticket, accounts)}"
    organization_text = ""
    if reason in lti_onboarding.SHOW_ORGANIZATION_TEXT and organization:
        organization_text = lti_onboarding.own_page_text(organization)
    return templates.TemplateResponse("lti_onboarding.html", {
        "request": request,
        "ticket": ticket_token,
        "guest_teams": None if accounts else team_launch.options(db_manager, ticket),
        "team_error": reason == "team_refused",
        "page_text": lti_onboarding.page_text(db_manager, allowed or ()),
        "error": lti_onboarding.MESSAGES.get(reason, "") if reason else "",
        "organization_text": organization_text,
        "can_retry": reason != "rate_limited",
        "back_url": back_url,
        "adding": bool(accounts),
        "context_title": ticket.get("lti_context_title") or "",
    }, status_code=status_code, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'"})


@router.post("/teams/guest")
async def guest_team(request: Request):
    """Only the verified instructor's ticket can establish a guest identity."""
    from lamb.lti_router import SESSION_EXPIRED_HTML, db_manager
    form = await request.form()
    token = str(form.get("ticket", ""))
    ticket = lti_onboarding.read_ticket(token)
    if not ticket or not lti_onboarding.within_session(ticket) or await run_in_threadpool(_creator_users_for, ticket):
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
    try:
        session = await run_in_threadpool(team_launch.guest_session, db_manager, ticket,
            str(form.get("team_code", "")).strip(), str(form.get("team_id", "")))
    except HTTPException as error:
        limited = error.status_code == 429
        return await run_in_threadpool(_onboarding_page, request, token,
            "rate_limited" if limited else "team_refused", None, 429 if limited else 403)
    return team_launch.handoff(session)


@router.post("/grading/creator")
async def grading_creator(request: Request):
    """Same-window entry from Supervised Assessment, with the original launch as the authority."""
    from lamb.lti_router import SESSION_EXPIRED_HTML, _validate_lti_jwt, db_manager, manager
    form = await request.form()
    token = str(form.get("token", ""))
    data = _validate_lti_jwt(token, "file_eval") or _validate_lti_jwt(token, "dashboard")
    activity = activity_access.activity_by_id(db_manager, data.get("lti_activity_id")) if data else None
    if not lti_onboarding.grading_creator_access(activity, data):
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
    if "creator_user_id" in form:
        try:
            account = int(form["creator_user_id"])
        except (ValueError, TypeError):
            return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
        url = await run_in_threadpool(_creator_url, request, data, account)
        if not url:
            return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
        return RedirectResponse(url, status_code=303)
    # This link is only offered to an instructor without a usable account. It cannot
    # issue a setup token or change the owner of the current assessment.
    if await run_in_threadpool(lti_onboarding.creator_access, db_manager, manager, data):
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
    return await _code_page_for_launch(request, data)


@router.get("/onboarding")
async def lti_onboarding_add_organization(request: Request, token: str = ""):
    """An instructor who is already a creator adds an organization with a creator code.
    Reached from the activity setup with its own token, within four hours of the launch."""
    from lamb.lti_router import SESSION_EXPIRED_HTML, _validate_lti_jwt
    data = _validate_lti_jwt(token, "setup")
    if not data or not lti_onboarding.within_session(data):
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
    return await _code_page_for_launch(request, data)


async def _code_page_for_launch(request, data):
    lms_user_id = data.get("lti_lms_user_id", "")
    ticket = lti_onboarding.issue_ticket(
        lms_user_id=lms_user_id, lms_email=data.get("lti_lms_email", ""), display_name=data.get("lti_display_name", ""),
        resource_link_id=data.get("lti_resource_link_id", ""), context_id=data.get("lti_context_id", ""),
        context_title=data.get("lti_context_title", ""),
        protocol="1.3" if is_scoped(data.get("lti_lms_instance")) else "1.1",
        lms_instance=data.get("lti_lms_instance", ""), username=data.get("lti_username", ""),
        launched_at=lti_onboarding.launched_at(data))
    return await run_in_threadpool(_onboarding_page, request, ticket)


@router.post("/onboarding")
async def lti_onboarding_redeem(request: Request):
    """Redeem a creator code. Reachable only with the ticket of a verified instructor launch.

    A person with no account before the code goes on to LAMB Creator: there is nothing to set
    an activity up with yet. A creator adding an organization goes back to the choice of
    organization, with the new one chosen.
    """
    from lamb.lti_router import SESSION_EXPIRED_HTML, db_manager, manager
    form_data = await request.form()
    ticket_token = str(form_data.get("ticket", ""))
    ticket = lti_onboarding.read_ticket(ticket_token)
    if not ticket:
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
    result = await run_in_threadpool(lti_onboarding.redeem, db_manager, manager, ticket, str(form_data.get("code", "")))
    if not result.ok:
        return await run_in_threadpool(
            _onboarding_page, request, ticket_token, result.reason, result.organization,
            429 if result.reason == "rate_limited" else 400)
    creator = result.creator_user
    if result.first_account:
        url = await run_in_threadpool(_creator_url, request, ticket, creator["id"])
        if url:
            return RedirectResponse(url=url, status_code=303)
    accounts = await run_in_threadpool(_creator_users_for, ticket)
    setup_token = _setup_jwt_from(ticket, accounts or [creator])
    return RedirectResponse(
        url=f"{manager.get_public_base_url(request)}/m/chat/setup?token={setup_token}&org={creator['organization_id']}",
        status_code=303)


@router.post("/creator-session")
async def lti_creator_session(request: Request):
    """Address of LAMB Creator for one of the instructor's LTI creator accounts.

    LTI creators have no password and reach Creator only through the LMS. The setup or
    dashboard token of a launch made in the last four hours may ask for it; the address
    carries the way back to the activity. Regular creators sign in on the login page.
    """
    from lamb.lti_router import _validate_lti_jwt
    try:
        body = await request.json()
    except Exception:
        body = {}
    token = str(body.get("token", ""))
    data = _validate_lti_jwt(token, "setup") or _validate_lti_jwt(token, "dashboard")
    try:
        creator_user_id = int(body.get("creator_user_id"))
    except (TypeError, ValueError):
        creator_user_id = None
    url = None
    if data and creator_user_id is not None:
        url = await run_in_threadpool(_creator_url, request, data, creator_user_id)
    if not url:
        return JSONResponse({"detail": "Open the activity from your LMS again to enter LAMB Creator."}, status_code=403)
    return JSONResponse({"url": url})


@router.get("/return")
async def lti_return_to_activity(request: Request, token: str = ""):
    """Back from LAMB Creator to the activity the person came from, within four hours of the launch:
    its dashboard when it is set up, else the choice of organization and the setup."""
    from lamb.lti_router import SESSION_EXPIRED_HTML, _get_activity_module, db_manager, manager
    data = lti_onboarding.read_return(token)
    if not data:
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
    lms_user_id = data["lti_lms_user_id"]
    try:
        activity = db_manager.get_lti_activity_by_resource_link(data["lti_resource_link_id"])
        if activity and activity['status'] == 'active':
            ctx = LTIContext(
                resource_link_id=data["lti_resource_link_id"], lms_user_id=lms_user_id, lms_email=data.get("lti_lms_email", ""),
                username=data.get("lti_username") or lms_user_id, display_name=data.get("lti_display_name") or "Instructor",
                roles="Instructor", is_instructor=True, context_id=data.get("lti_context_id", ""),
                context_title=data.get("lti_context_title", ""), lms_instance=data.get("lti_lms_instance", ""),
                launched_at=lti_onboarding.launched_at(data) or 0,
                lti_version="1.3" if is_scoped(data.get("lti_lms_instance")) else "1.1",
                registration_id=data.get("lti13_registration_id"), deployment_id=data.get("lti13_deployment_id"))
            return await run_in_threadpool(_get_activity_module(activity).on_instructor_launch, ctx)
        accounts = await run_in_threadpool(_creator_users_for, data)
    except ValueError:
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
    if not accounts:
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)
    return RedirectResponse(
        url=f"{manager.get_public_base_url(request)}/m/chat/setup?token={_setup_jwt_from(data, accounts)}", status_code=303)


# =============================================================================
# Reconfigure Activity
# =============================================================================

@router.post("/reconfigure")
async def lti_reconfigure_activity(request: Request):
    """Reconfigure an existing activity's assistant selection from the instructor's verified course launch."""
    from lamb.lti_router import (
        SESSION_EXPIRED_HTML,
        _get_activity_module,
        _validate_lti_jwt,
        db_manager,
        logger,
        manager,
    )
    try:
        form_data = await request.form()
        token = form_data.get("token", "")
        data = _validate_lti_jwt(token, "dashboard")
        if not data:
            return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)

        resource_link_id = data.get("lti_resource_link_id")
        activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)
        if not activity:
            return HTMLResponse("<h2>Error</h2><p>Activity not found.</p>", status_code=404)

        creator = activity_access.selection_account(db_manager, activity, data)

        assistant_ids_str = form_data.getlist("assistant_ids")
        assistant_ids = [int(x) for x in assistant_ids_str if x]
        if not assistant_ids:
            return HTMLResponse("<h2>Error</h2><p>Please select at least one assistant.</p>", status_code=400)

        activity_access.validate_assistants(db_manager, activity, creator, assistant_ids,
                                           evaluator=activity.get('activity_type') == 'file_evaluation')


        # DB update - returns (added_ids, removed_ids)
        added_ids, removed_ids = manager.reconfigure_activity(activity, assistant_ids)

        # Notify the module of any change to the assistant selection.
        module = _get_activity_module(activity)
        module.on_activity_reconfigured(activity, added_ids, removed_ids)

        public_base = manager.get_public_base_url(request)
        return RedirectResponse(
            url=f"{public_base}/lamb/v1/lti/dashboard?resource_link_id={resource_link_id}&token={token}",
            status_code=303
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error reconfiguring activity: {str(e)}", exc_info=True)
        return HTMLResponse(f"<h2>Error</h2><p>{str(e)}</p>", status_code=500)
