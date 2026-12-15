"""An instructor can enter a Team from a verified LMS launch without creating an account."""
from fastapi import HTTPException

from lamb import lti_onboarding as onboarding
from lamb.lti13.protocol import js, script_page
from lamb.teams import service as teams, workspace


def instructor(ticket):
    # A guest has no organization or personal Creator to disambiguate installations.
    instance = ticket.get("lti_lms_instance")
    if not instance or not instance.strip() or not onboarding.within_session(ticket):
        raise HTTPException(403, "Open Teams through your LMS")
    return teams.lms_actor(instance, ticket["lti_lms_user_id"], ticket.get("lti_display_name"))


def options(db, ticket):
    if not ticket.get("lti_lms_instance") or not onboarding.within_session(ticket):
        return None
    with teams.connection(db) as (c, p):
        # The existing organization-code screen remains available during upgrades.
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                         (p + "creator_teams",)).fetchone():
            return None
        if not c.execute(f"SELECT 1 FROM {p}creator_teams LIMIT 1").fetchone():
            return None
    return teams.mine(db, instructor(ticket))["teams"]


def check_attempts(db, actor):
    with teams.connection(db) as (c, p):
        count = c.execute(f"""SELECT count(*) FROM {p}lti_onboarding_attempts
            WHERE identity_hash=? AND attempted_at>?""",
            (teams.digest(actor.key), teams.now() - onboarding.ATTEMPT_WINDOW_SECONDS)).fetchone()[0]
    if count >= onboarding.MAX_FAILED_ATTEMPTS:
        raise HTTPException(429, "Too many attempts")


def failed(db, actor, launch_id):
    with teams.connection(db, write=True) as (c, p):
        c.execute(f"""INSERT INTO {p}lti_onboarding_attempts
            (identity_hash,launch_id,outcome,attempted_at) VALUES (?,?,'team_refused',?)""",
            (teams.digest(actor.key), launch_id, teams.now()))


def guest_session(db, ticket, code, reopen):
    actor = instructor(ticket)
    if reopen:
        # The caller selects an existing membership. An id can never grant a new one.
        if not reopen.isascii() or not reopen.isdigit() or len(reopen) > 18 or code:
            raise HTTPException(403, "Team unavailable")
        team_id = int(reopen)
    else:
        check_attempts(db, actor)
        try:
            team_id = teams.join(db, actor, code)["team_id"]
        except HTTPException:
            failed(db, actor, ticket["lti_launch_id"])
            raise
    return workspace.open_workspace(db, actor, team_id,
        until=onboarding.launched_at(ticket) + onboarding.ACTIVITY_SESSION_SECONDS)


def handoff(session):
    """The token stays out of URLs, history, localStorage and the surrounding LMS frame."""
    return script_page(
        'try { sessionStorage.setItem("lamb-team-v1", JSON.stringify(' + js(session) + '));'
        'window.location.replace("/assistants"); } catch (e) {'
        'document.getElementById("status").textContent='
        '"Allow storage in this tab, then open the activity again from your LMS."; }',
        message="Opening your Team…")
