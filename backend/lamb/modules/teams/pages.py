"""The instructor's code and the learner's invitation have distinct, short-lived tickets."""
from pathlib import Path
import secrets

from fastapi import APIRouter, Form, HTTPException
from fastapi.responses import HTMLResponse
from jinja2 import Environment, FileSystemLoader

from lamb import auth, lti_onboarding as onboarding
from lamb.lti13.protocol import script_page
from lamb.teams import launch as team_launch, service as teams, workspace, workshop


router = APIRouter()
PREFIX = "/lamb/v1/modules/teams"
TEMPLATE = Environment(loader=FileSystemLoader(Path(__file__).parent), autoescape=True).get_template("workshop.html")


def database():
    from lamb.lti_router import db_manager
    return db_manager


def _ticket(kind, claims):
    return auth.create_token({**claims, "lti_type": kind, "lti_launch_id": secrets.token_hex(16)},
                             expires_delta=onboarding.TICKET_LIFETIME)


def _read(ticket, kind):
    data = auth.decode_token(ticket)
    if not data or data.get("lti_type") != kind or not onboarding.within_session(data):
        raise HTTPException(403, "Session expired. Open your Team activity again.")
    return data


def _page(status=200, **values):
    return HTMLResponse(TEMPLATE.render(prefix=PREFIX, **values), status_code=status,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                 "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'"})


def manage_url(claims, activity):
    fields = {k: claims[k] for k in ("activity_creator_id", "lti_lms_user_id", "lti_lms_instance",
              "lti_context_id", "lti_launched_at", "lti_resource_link_id") if k in claims}
    return PREFIX + "/manage#" + _ticket("teams.manage", {**fields, "lti_activity_id": activity["id"]})


@router.get("/manage")
def start():
    # Keep the ticket out of HTTP request URLs and remove it from browser history.
    return script_page("""
        const ticket = location.hash.slice(1);
        history.replaceState(null, "", location.pathname);
        const form = document.createElement("form");
        form.method = "post";
        const input = document.createElement("input");
        input.type = "hidden";
        input.name = "ticket";
        input.value = ticket;
        form.append(input);
        document.body.append(form);
        form.submit();
    """)


@router.post("/manage")
def manage(ticket: str = Form(...), action: str = Form("")):
    claims = _read(ticket, "teams.manage")
    return _page(instructor=True, ticket=ticket, **workshop.manage(database(), claims, action))


def _participant(db, claims):
    activity, team_id = workshop.activity_for(db, claims)
    actor = teams.lms_actor(claims["lti_lms_instance"], claims["lti_lms_user_id"],
                            claims.get("lti_display_name"), activity_id=activity["id"])
    return actor, team_id


def launch(ctx, *, instructor):
    db = database()
    activity = db.get_lti_activity_by_resource_link(ctx.resource_link_id)
    workshop.validate_launch(activity, ctx.lms_instance, ctx.context_id)
    claims = {"lti_activity_id": activity["id"], "lti_resource_link_id": ctx.resource_link_id,
              "lti_lms_user_id": ctx.lms_user_id, "lti_lms_instance": ctx.lms_instance,
              "lti_context_id": ctx.context_id, "lti_display_name": ctx.display_name,
              "lti_launched_at": ctx.launched_at}
    if instructor:
        return manage(_ticket("teams.manage", claims), "")
    actor, team_id = _participant(db, claims)
    with teams.connection(db) as (c, p):
        joined = c.execute(f"""SELECT 1 FROM {p}team_members WHERE team_id=? AND actor_key=?
                              AND removed_at IS NULL""", (team_id, actor.key)).fetchone()
    return _page(instructor=False, ticket=_ticket("teams.study", claims),
                 course=activity["context_title"], joined=bool(joined))


@router.post("/open")
def enter(ticket: str = Form(...), team_code: str = Form("")):
    try:
        return _open(ticket, team_code)
    except HTTPException as error:
        # A failed form opens in its own tab. Do not echo a code or a ticket into that page.
        if error.status_code == 429:
            message = "Too many attempts. Wait 15 minutes, then open the activity again from your LMS."
        elif error.status_code == 400:
            message = "This code is unavailable for this activity. Close this tab and check the class code with your teacher."
        else:
            message = "Reopen the original activity in your LMS. If access is still unavailable, contact your teacher."
        return _page(status=error.status_code, problem=message)


def _open(ticket, team_code):
    claims = _read(ticket, "teams.study")
    db = database()
    actor, team_id = _participant(db, claims)
    if team_code:
        team_launch.check_attempts(db, actor)
        try:
            teams.join(db, actor, team_code)
        except HTTPException:
            team_launch.failed(db, actor, claims["lti_launch_id"])
            raise
    session = workspace.open_workspace(db, actor, team_id,
        until=onboarding.launched_at(claims) + onboarding.ACTIVITY_SESSION_SECONDS)
    return team_launch.handoff(session)
