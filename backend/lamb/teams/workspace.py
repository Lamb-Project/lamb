"""Short lived, revocable Team access. Only the Creator workspace dependency accepts it."""
from dataclasses import dataclass
import secrets

from fastapi import HTTPException

from lamb.auth_context import AuthContext
from lamb.lti_onboarding import ACTIVITY_SESSION_SECONDS
from lamb.teams import service as teams, support

PREFIX = "lwt_"


@dataclass(kw_only=True)
class Workspace(AuthContext):
    """Resource calls use the Team's stable owner. History and permissions use the person."""
    team: dict
    session_digest: str
    expires_at: int
    creator_user_id: int | None
    is_host_creator: bool = False
    created_id: str | None = None
    support_id: str | None = None

    def profile(self):
        return {"team": {**teams._public(self.team), "display_name": self.team["display_name"],
                         "kind": self.team["kind"],
                         **({"student_id": self.team["student_id"], "activity_id": self.team["activity_id"]}
                            if self.team["kind"] == "student" else {})},
                "email": self.user["email"], "expires_at": self.expires_at,
                "personal": self.creator_user_id is not None,
                **({"support": True} if self.support_id else {})}


def created(auth, resource_id):
    """Attach the new id to the current request's history without inspecting response bodies."""
    if isinstance(auth, Workspace) and resource_id is not None:
        auth.created_id = str(resource_id)


def expired():
    return HTTPException(401, "Please open the Team again", headers={"WWW-Authenticate": "Bearer"})


def open_workspace(db, actor, team_id, *, until, support_id=None):
    stamp = teams.now()
    expires = min(int(until), stamp + ACTIVITY_SESSION_SECONDS)
    if expires <= stamp:
        raise expired()
    token = PREFIX + secrets.token_urlsafe(32)
    if support_id:
        # Store only a digest of the *whole* handle. Removing or substituting
        # the parent reference cannot turn this into a normal Team session.
        token += "." + support_id
    with teams.connection(db, write=True) as (c, p):
        member = teams.membership(db, c, p, actor, team_id)
        if support_id and member["creator_user_id"] != actor.user_id:
            raise expired()
        c.execute(f"DELETE FROM {p}team_sessions WHERE expires_at<=?", (stamp,))
        c.execute(f"""INSERT INTO {p}team_sessions
            (digest,member_id,creator_user_id,lms_instance,issued_at,expires_at) VALUES (?,?,?,?,?,?)""",
            (teams.digest(token), member["member_id"], actor.user_id, actor.instance, stamp, expires))
        teams.event(c, p, member, "support.enter" if support_id else "team.enter")
    return {"token": token, **resolve(db, token).profile()}


def enter(db, auth, team_id):
    until = auth.token_payload.get("exp") or 0
    claim = auth.token_payload.get("takeover")
    if claim is not None:
        actor = support.member(db, auth, team_id)
        return open_workspace(db, actor, team_id, until=min(until, claim["expires_at"]), support_id=claim["id"])
    actor = teams.person(auth)
    if actor.instance is not None:
        launched = auth.token_payload["lti_identity"].get("launched_at") or 0
        until = min(until, launched + ACTIVITY_SESSION_SECONDS)
    return open_workspace(db, actor, team_id, until=until)


def resolve(db, token):
    handle, separator, support_id = token.partition(".")
    if not handle.startswith(PREFIX) or len(handle) != 47 or (separator and len(support_id) != 32):
        raise expired()
    fingerprint = teams.digest(token)
    with teams.connection(db) as (c, p):
        session = c.execute(f"""SELECT s.creator_user_id,s.lms_instance,s.expires_at,personal.organization_id AS home_org,
            m.actor_key,m.team_id,m.kind,m.activity_id,m.display_name,u.user_email
            FROM {p}team_sessions s JOIN {p}team_members m ON m.id=s.member_id
            JOIN {p}Creator_users u ON u.id=m.team_id
            LEFT JOIN {p}Creator_users personal ON personal.id=s.creator_user_id AND personal.enabled=1
            WHERE s.digest=? AND s.expires_at>? AND m.removed_at IS NULL""",
            (fingerprint, teams.now())).fetchone()
        if not session:
            if support_id:
                raise expired()
            from .workshop import student_workspace
            return student_workspace(db, c, p, fingerprint)
        actor = teams.Actor(session["actor_key"], session["display_name"], session["kind"],
                            session["creator_user_id"], session["lms_instance"], session["activity_id"])
        # Revalidate support first so a disabled target also ends the parent.
        if support_id and not support.active(db, support_id, actor):
            c.execute(f"DELETE FROM {p}team_sessions WHERE digest=?", (fingerprint,))
            c.commit()
            raise expired()
        try:
            member = teams.membership(db, c, p, actor, session["team_id"])
        except HTTPException as exc:
            raise expired() from exc
    if support_id and member["creator_user_id"] != actor.user_id:
        raise expired()
    org = db.get_organization_by_id(member["organization_id"])
    user = db.get_creator_user_by_email(session["user_email"])
    if (not user or user["enabled"] or user["auth_provider"] != "team" or not org
            or org["status"] == "suspended" or user["organization_id"] != org["id"]):
        raise expired()
    user["organization"] = org
    return Workspace(user=user, token_payload={}, organization=org, organization_role="member",
                     features=(org.get("config") or {}).get("features") or {},
                     team=dict(member), session_digest=fingerprint, expires_at=session["expires_at"],
                     is_host_creator=session["home_org"] == member["organization_id"],
                     creator_user_id=actor.user_id, support_id=support_id or None)


def leave(db, auth):
    with teams.connection(db, write=True) as (c, p):
        table = "workshop_sessions" if auth.team["kind"] == "student" else "team_sessions"
        c.execute(f"DELETE FROM {p}{table} WHERE digest=?", (auth.session_digest,))
        teams.event(c, p, auth.team, "support.leave" if auth.support_id else "team.leave")


def _deletable_drafts(c, p, auth, ids):
    """IDs the acting member may delete if unpublished. Edits never transfer authorship."""
    if not ids or auth.support_id:
        return set()
    if auth.team["role"] == "owner":
        return set(ids)
    # Older drafts with no recorded creation remain manageable by the Team owners.
    placeholders = ",".join("?" for _ in ids)
    # A workshop student has a separate log, already tied to one activity.
    student = auth.team["kind"] == "student"
    log = f"{p}workshop_events WHERE student_id=?" if student else f"{p}team_events WHERE team_id=? AND member_id=?"
    author = (auth.team["student_id"],) if student else (auth.team["team_id"], auth.team["member_id"])
    rows = c.execute(f"""SELECT resource FROM {log} AND event='create_assistant_directly'
        AND status BETWEEN 200 AND 299 AND resource IN ({placeholders})""", (*author, *ids))
    return {row[0] for row in rows}


def mark_team_drafts(db, auth, assistants):
    """One history lookup for the entire page. Only the Team's own drafts qualify."""
    if not isinstance(auth, Workspace):
        return
    ids = [str(a["id"]) for a in assistants
           if a.get("owner") == auth.user["email"] and not a.get("published")]
    with teams.connection(db) as (c, p):
        allowed = _deletable_drafts(c, p, auth, ids)
    for assistant in assistants:
        assistant["can_delete_team_draft"] = str(assistant["id"]) in allowed


def delete_draft(db, auth, assistant_id):
    """Serialize deletion with publication, including owner and member requests in different tabs."""
    from lamb.assistant_availability import InvalidAvailability, change

    with teams.connection(db, write=True) as (c, p):
        if not _deletable_drafts(c, p, auth, [str(assistant_id)]):
            raise HTTPException(403, "Only the draft author or a Team owner can delete this draft")
        try:
            # A concurrent publication sees a disabled assistant if this transaction won.
            change(c, p, assistant_id, False)
        except InvalidAvailability as exc:
            status = 409 if auth.team["role"] == "owner" else 403
            raise HTTPException(status, "The Team owner must unpublish this assistant first") from exc
        deleted = c.execute(f"""UPDATE {p}assistants SET owner='deleted_assistant@owi.com',
            name=name || '_deleted_' || ? WHERE id=? AND owner=?""",
            (teams.now(), assistant_id, auth.user["email"]))
        if not deleted.rowcount:
            raise HTTPException(404, "Team assistant unavailable")
    return {"message": "Assistant soft deleted successfully"}


def require_workspace(auth):
    if not isinstance(auth, Workspace):
        raise HTTPException(403, "Open a Team first")
    return auth
