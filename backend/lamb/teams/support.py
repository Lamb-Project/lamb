"""Team support follows a live platform administrator's 'Log in as user' session."""
from fastapi import HTTPException

from lamb import lti_access, lti_onboarding
from lamb.services import takeover
from lamb.teams import service as teams


def identities(db, user):
    """Match the actual Creator account. Never guess identities from names or email."""
    uid = user["id"]
    name = user.get("name") or user.get("user_name") or "Creator"
    if user.get("auth_provider") == "lti_creator":
        subject = user.get("lti_user_id")
        if subject:
            for instance in lti_onboarding.instances_of(db, subject).get(uid, ()):
                if instance and lti_access.organization_allowed(db, user["organization_id"], instance):
                    yield teams.lms_actor(instance, subject, name, user_id=uid)
    elif user.get("user_type") == "creator" and user.get("auth_provider") != "team":
        yield teams.Actor(f"user:{uid}", name, "creator", uid)


def memberships(db, auth):
    """Only account-bound memberships. An LMS guest or a course student has no takeover target."""
    claim = auth.token_payload.get("takeover")
    if not isinstance(claim, dict) or not claim.get("id"):
        return
    user = takeover.active_target(claim["id"], team_user_id=auth.user["id"])
    if not user:
        return
    for actor in identities(db, user):
        with teams.connection(db) as (c, p):
            rows = c.execute(teams._select(p) + """
                AND m.actor_key=? AND m.creator_user_id=? AND m.kind=? ORDER BY o.name, t.name, t.id
            """, (actor.key, actor.user_id, actor.kind)).fetchall()
        for row in rows:
            if teams._may_enter(db, actor, row["organization_id"]):
                yield actor, row


def choices(db, auth):
    return [{key: row[key] for key in ("team_id", "name", "organization_name")}
            for _, row in memberships(db, auth)]


def member(db, auth, team_id):
    for actor, row in memberships(db, auth):
        if row["team_id"] == team_id:
            return actor
    raise HTTPException(403, "Team support is unavailable")


def active(db, support_id, actor):
    if not actor.user_id:
        return False
    user = takeover.active_target(support_id, team_user_id=actor.user_id)
    return bool(user and any(a.key == actor.key for a in identities(db, user)))
