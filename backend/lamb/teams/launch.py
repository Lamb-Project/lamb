"""An instructor can enter a Team from a verified LMS launch without creating an account."""
from fastapi import HTTPException

from lamb import lti_access, lti_onboarding as onboarding
from lamb.lti13.protocol import js, script_page
from lamb.teams import service as teams, workspace


def instructor(ticket):
    # A guest has no organization or personal Creator to disambiguate installations.
    instance = ticket.get("lti_lms_instance")
    if not instance or not instance.strip() or not onboarding.within_session(ticket):
        raise HTTPException(403, "Open Teams through your LMS")
    return teams.lms_actor(instance, ticket["lti_lms_user_id"], ticket.get("lti_display_name"))


def activity_team(db, ticket):
    """The Team attached to this instructor launch. Never accept a Team id from the form."""
    from lamb.activity_access import teaching_session
    if not teaching_session(ticket) and ticket.get("lti_type") != "teams.manage":
        return None
    if not onboarding.within_session(ticket):
        return None
    if not ticket.get("lti_lms_user_id") or not ticket.get("lti_lms_instance"):
        return None
    actor = instructor(ticket)
    with teams.connection(db) as (c, p):
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                         (p + "creator_teams",)).fetchone():
            return None
        row = c.execute(f"""SELECT t.id,t.name,t.organization_id,m.creator_user_id
            FROM {p}lms_activities a JOIN {p}lti_activities l ON l.id=a.activity_id
            JOIN {p}creator_teams t ON t.id=a.owner_id AND t.organization_id=a.organization_id
            JOIN {p}team_members m ON m.team_id=t.id AND m.removed_at IS NULL
            JOIN {p}lms_instructors i ON i.activity_id=a.activity_id AND i.identity_id=m.identity_id AND i.active=1
            JOIN {p}Creator_users u ON u.id=t.id AND u.auth_provider='team'
            WHERE l.id=? AND l.resource_link_id=? AND l.status='active' AND m.actor_key=?""",
            (ticket.get("lti_activity_id"), ticket.get("lti_resource_link_id"), actor.key)).fetchone()
    if not row or not lti_access.organization_allowed(db, row["organization_id"], actor.instance):
        return None
    return row


def open_activity_team(db, ticket):
    team = activity_team(db, ticket)
    if not team:
        raise HTTPException(403, "Reopen your Team activity in the course")
    actor = teams.lms_actor(ticket["lti_lms_instance"], ticket["lti_lms_user_id"],
                            ticket.get("lti_display_name"), user_id=team["creator_user_id"])
    return handoff(workspace.open_workspace(db, actor, team["id"],
        until=onboarding.launched_at(ticket) + onboarding.ACTIVITY_SESSION_SECONDS))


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
