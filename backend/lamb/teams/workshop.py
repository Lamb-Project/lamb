"""An ungraded workshop binds one Team to one installation, course and resource link."""
import json

from fastapi import HTTPException

from lamb import lti_access
from lamb.teams import service as teams


def unavailable():
    return HTTPException(403, "Open this Team activity in its original course")


def binding(activity):
    if not activity or activity["activity_type"] != "teams" or activity["status"] != "active":
        raise unavailable()
    try:
        config = json.loads(activity["setup_config"] or "{}")
        if (type(config["team_id"]) is not int or not config["instance"] or not config["course"]
                or config["course"] != activity["context_id"]
                or config["link"] != activity["resource_link_id"]):
            raise unavailable()
    except (ValueError, KeyError, TypeError) as exc:
        raise unavailable() from exc
    return config


def validate_launch(activity, instance, course):
    config = binding(activity)
    from lamb.lti13.store import installation_of
    try:
        # A previous registration can be replaced. The activity already records
        # the installation, so only resolve the current launch.
        origin = activity.get("lms_origin") or installation_of(config["instance"])
        current = installation_of(instance)
    except ValueError:
        raise unavailable() from None
    if not current or not lti_access.same_instance(current, origin) or course != config["course"]:
        raise unavailable()
    return config


def _owned(c, p, creator):
    return c.execute(teams._select(p) + f"""
        AND (m.role='owner' OR m.co_owner=1) AND m.creator_user_id=? AND t.organization_id=?
        AND EXISTS (SELECT 1 FROM {p}Creator_users a WHERE a.id=m.creator_user_id
                    AND a.enabled=1 AND a.user_type='creator' AND a.organization_id=t.organization_id)
        ORDER BY t.name, t.id""", (creator["id"], creator["organization_id"])).fetchall()


def choices(db, claims, creators):
    instance = claims.get("lti_lms_instance")
    if not instance or not claims.get("lti_context_id") or not claims.get("lti_resource_link_id"):
        return {}
    result = {}
    with teams.connection(db) as (c, p):
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                         (p + "creator_teams",)).fetchone():
            return {}
        for creator in creators:
            rows = _owned(c, p, creator)
            if rows and lti_access.organization_allowed(db, creator["organization_id"], instance):
                result[creator["organization_id"]] = [{"id": row["team_id"], "name": row["name"]} for row in rows]
    return result


def co_owned(db, claims):
    """The Teams this instructor co-owns in the organizations where they have no personal account."""
    from lamb.lti_onboarding import within_session
    from lamb.teams.launch import instructor
    if (not claims.get("lti_lms_instance") or not claims.get("lti_context_id")
            or not claims.get("lti_resource_link_id") or not within_session(claims)):
        return {}
    actor, result = instructor(claims), {}
    with teams.connection(db) as (c, p):
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                         (p + "creator_teams",)).fetchone():
            return {}
        rows = c.execute(teams._select(p) + f"""
            AND m.actor_key=? AND m.kind='instructor' AND m.co_owner=1 AND m.identity_id IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM {p}lti_creators x
                            WHERE x.identity_id=m.identity_id AND x.organization_id=t.organization_id)
            ORDER BY t.name, t.id""", (actor.key,)).fetchall()
    for row in rows:
        if lti_access.organization_allowed(db, row["organization_id"], actor.instance):
            result.setdefault(row["organization_id"], []).append({"id": row["team_id"], "name": row["name"]})
    return result


def co_owner_account(db, claims, organization_id, team_id):
    """The Team's account, for a co-owner without a personal one. None when the Team is not theirs."""
    if type(team_id) is not int or team_id not in {
            row["id"] for row in co_owned(db, claims).get(organization_id, [])}:
        return None
    return {**db.get_creator_user_by_id(team_id), "user_name": claims.get("lti_display_name") or "Instructor"}


def offered_to_co_owner(module):
    """What a Team can hold: its assistants in a class, or its workshop."""
    return module.requires_assistants or module.name == "teams"


def setup(db, claims, creator, team_id):
    org = creator["organization_id"]
    available = choices(db, claims, [creator]).get(org) or co_owned(db, claims).get(org, [])
    if type(team_id) is not int or team_id not in {row["id"] for row in available}:
        raise HTTPException(403, "Choose a Team you own in this organization")
    return {"team_id": team_id, "instance": claims["lti_lms_instance"],
            "course": claims["lti_context_id"], "link": claims["lti_resource_link_id"],
            "member_key": teams.lms_actor(claims["lti_lms_instance"], claims["lti_lms_user_id"], "").key}


def bind(db, activity_id, data):
    config = {k: data[k] for k in ("team_id", "instance", "course", "link")}
    with teams.connection(db, write=True) as (c, p):
        changed = c.execute(f"""UPDATE {p}lti_activities SET setup_config=?
            WHERE id=? AND activity_type='teams' AND status='active' AND resource_link_id=?
            AND context_id=? AND COALESCE(setup_config,'{{}}')='{{}}' AND owner_email=?
            AND EXISTS (SELECT 1 FROM {p}team_members m
                JOIN {p}creator_teams t ON t.id=m.team_id
                LEFT JOIN {p}Creator_users u ON u.id=m.creator_user_id
                WHERE m.team_id=? AND (m.role='owner' OR m.co_owner=1) AND m.removed_at IS NULL
                AND m.actor_key=? AND COALESCE(u.enabled,1)=1
                AND t.organization_id={p}lti_activities.organization_id)""",
            (json.dumps(config), activity_id, config["link"], config["course"],
             data["configured_by_email"], config["team_id"], data["member_key"]))
        if changed.rowcount != 1:
            raise unavailable()


def activity_for(db, claims):
    activity = db.get_lti_activity_by_resource_link(claims["lti_resource_link_id"])
    config = binding(activity)
    if (claims.get("lti_activity_id") != activity["id"]
            or not lti_access.organization_allowed(db, activity["organization_id"], claims.get("lti_lms_instance"))):
        raise unavailable()
    if "activity_creator_id" in claims:
        raise unavailable()
    validate_launch(activity, claims.get("lti_lms_instance"), claims.get("lti_context_id"))
    return activity, config["team_id"]


def manage(db, claims, before=None):
    """Only a signed instructor launch for this instance can mint a manage ticket."""
    from lamb.activity_access import current_instructor
    activity, team_id = activity_for(db, claims)
    if not current_instructor(db, activity, claims.get("lti_lms_user_id"), claims.get("lti_lms_instance")):
        raise unavailable()
    with teams.connection(db) as (c, p):
        team = c.execute(f"SELECT name FROM {p}creator_teams WHERE id=? AND organization_id=?",
                         (team_id, activity["organization_id"])).fetchone()
        if not team:
            raise unavailable()
        rows = c.execute(f"""SELECT e.id,e.created_at,e.display_name,e.student_id,e.event,e.status,e.resource
            FROM {p}workshop_events e JOIN {p}lms_students s ON s.id=e.student_id
            WHERE s.activity_id=? AND (? IS NULL OR e.id<?) ORDER BY e.id DESC LIMIT 101""",
            (activity["id"], before, before)).fetchall()
    return dict(name=team["name"], course=activity["context_title"], events=rows[:100],
                earlier=rows[99]["id"] if len(rows)>100 else None)


def open_student(db, claims):
    """A signed learner ticket can only create an activity session. No staff grants."""
    import secrets
    from . import workspace
    from . import TEAM_SUFFIX
    from lamb.lti_onboarding import launched_at, ACTIVITY_SESSION_SECONDS
    activity, team_id = activity_for(db, claims)
    aid, org = activity["id"], activity["organization_id"]
    token = workspace.PREFIX + secrets.token_urlsafe(32)
    stamp = teams.now()
    expires = launched_at(claims) + ACTIVITY_SESSION_SECONDS
    with teams.connection(db, write=True) as (c, p):
        student = c.execute(f"""SELECT id FROM {p}lms_students WHERE activity_id=? AND lms_user_id=?""",
                            (aid, claims["lti_lms_user_id"])).fetchone()
        if not student or expires <= stamp:
            raise unavailable()
        if not c.execute(f"SELECT 1 FROM {p}workshop_spaces WHERE activity_id=?", (aid,)).fetchone():
            email = f"workshop-{secrets.token_hex(16)}{TEAM_SUFFIX}"
            uid = c.execute(f"""INSERT INTO {p}Creator_users
                (organization_id,user_email,user_name,user_type,user_config,created_at,updated_at,enabled,auth_provider,role)
                VALUES (?,?,?,'creator','{{}}',?,?,0,'team','user')""",
                (org, email, "Workshop " + str(aid), stamp, stamp)).lastrowid
            c.execute(f"INSERT INTO {p}workshop_spaces VALUES (?,?,?)", (aid, team_id, uid))
        c.execute(f"DELETE FROM {p}workshop_sessions WHERE expires_at<=?", (stamp,))
        c.execute(f"INSERT INTO {p}workshop_sessions VALUES (?,?,?,?,?)",
                  (teams.digest(token), student[0], claims["lti_display_name"] or "Student",
                   claims["lti_lms_instance"], expires))
        teams.event(c, p, {"kind":"student", "student_id":student[0],
                           "display_name":claims["lti_display_name"] or "Student"}, "workshop.enter")
    return {"token": token, **workspace.resolve(db, token).profile()}


def student_workspace(db, c, p, fingerprint):
    from .workspace import Workspace, expired
    row = c.execute(f"""SELECT s.student_id,s.display_name,s.instance,s.expires_at,u.user_email,t.id AS team_id,
        t.name,o.name AS organization_name,t.organization_id,a.id AS activity_id,a.resource_link_id,a.context_id
        FROM {p}workshop_sessions s JOIN {p}lms_students r ON r.id=s.student_id
        JOIN {p}lti_activities a ON a.id=r.activity_id
        JOIN {p}workshop_spaces w ON w.activity_id=a.id JOIN {p}creator_teams t ON t.id=w.team_id
        JOIN {p}organizations o ON o.id=t.organization_id AND o.id=a.organization_id
        JOIN {p}Creator_users u ON u.id=w.user_id AND u.organization_id=o.id AND u.auth_provider='team' AND u.enabled=0
        WHERE s.digest=? AND s.expires_at>? AND a.status='active'""", (fingerprint, teams.now())).fetchone()
    if not row:
        raise expired()
    try:
        _, team_id = activity_for(db, {"lti_activity_id":row["activity_id"], "lti_context_id":row["context_id"],
            "lti_resource_link_id":row["resource_link_id"], "lti_lms_instance":row["instance"]})
    except (HTTPException, ValueError):
        raise expired() from None
    if team_id != row["team_id"]:
        raise expired()
    user = db.get_creator_user_by_email(row["user_email"])
    org = db.get_organization_by_id(row["organization_id"])
    user["organization"] = org
    actor = {key:row[key] for key in ("team_id","name","organization_id","organization_name",
                                      "student_id","activity_id","display_name")}
    actor.update(kind="student", role="member", member_id=None)
    return Workspace(user=user, token_payload={}, organization=org, organization_role="member",
                     features=(org.get("config") or {}).get("features") or {}, team=actor,
                     session_digest=fingerprint, expires_at=row["expires_at"], creator_user_id=None)
