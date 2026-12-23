"""An ungraded workshop binds one Team to one installation, course and resource link."""
import json

from fastapi import HTTPException

from lamb import activity_access, lti_access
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
    if instance != config["instance"] or course != config["course"]:
        raise unavailable()
    return config


def validate_student(c, p, actor, member):
    # Recheck on every request. Disabling or deleting the activity ends even an open tab.
    row = c.execute(f"SELECT * FROM {p}lti_activities WHERE id=?", (actor.activity_id,)).fetchone()
    config = binding(row)
    if (member["kind"] != "student" or member["role"] != "member" or actor.user_id is not None
            or member["team_id"] != config["team_id"] or member["activity_id"] != actor.activity_id
            or row["organization_id"] != member["organization_id"] or actor.instance != config["instance"]):
        raise unavailable()


def _owned(c, p, creator):
    return c.execute(teams._select(p) + f"""
        AND m.role='owner' AND m.creator_user_id=? AND t.organization_id=?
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


def setup(db, claims, creator, team_id):
    available = choices(db, claims, [creator]).get(creator["organization_id"], [])
    if type(team_id) is not int or team_id not in {row["id"] for row in available}:
        raise HTTPException(403, "Choose a Team you own in this organization")
    return {"team_id": team_id, "instance": claims["lti_lms_instance"],
            "course": claims["lti_context_id"], "link": claims["lti_resource_link_id"]}


def bind(db, activity_id, data):
    config = {k: data[k] for k in ("team_id", "instance", "course", "link")}
    with teams.connection(db, write=True) as (c, p):
        changed = c.execute(f"""UPDATE {p}lti_activities SET setup_config=?
            WHERE id=? AND activity_type='teams' AND status='active' AND resource_link_id=?
            AND context_id=? AND COALESCE(setup_config,'{{}}')='{{}}' AND owner_email=?
            AND EXISTS (SELECT 1 FROM {p}team_members m
                JOIN {p}creator_teams t ON t.id=m.team_id
                JOIN {p}Creator_users u ON u.id=m.creator_user_id
                WHERE m.team_id=? AND m.role='owner' AND m.removed_at IS NULL
                AND u.user_email=? AND u.enabled=1 AND u.organization_id=t.organization_id
                AND t.organization_id={p}lti_activities.organization_id)""",
            (json.dumps(config), activity_id, config["link"], config["course"],
             data["configured_by_email"], config["team_id"], data["configured_by_email"]))
        if changed.rowcount != 1:
            raise unavailable()


def activity_for(db, claims):
    activity = db.get_lti_activity_by_resource_link(claims["lti_resource_link_id"])
    config = binding(activity)
    if (claims.get("lti_activity_id") != activity["id"]
            or not lti_access.organization_allowed(db, activity["organization_id"], config["instance"])):
        raise unavailable()
    if "activity_creator_id" in claims:
        raise unavailable()
    validate_launch(activity, claims.get("lti_lms_instance"), claims.get("lti_context_id"))
    return activity, config["team_id"]


def manage(db, claims, action):
    activity, team_id = activity_for(db, claims)
    creator = activity_access.require_owner(db, activity, claims)
    with teams.connection(db, write=bool(action)) as (c, p):
        owner = next((r for r in _owned(c, p, creator) if r["team_id"] == team_id), None)
        if not owner:
            raise HTTPException(403, "Only the Team owner can manage the activity code")
        code = None
        if action in ("issue", "revoke"):
            code = teams._rotate(c, p, owner, activity["id"], action == "revoke")
        elif action:
            raise HTTPException(400, "Unknown action")
        active = c.execute(f"""SELECT 1 FROM {p}team_invites
            WHERE team_id=? AND activity_id=? AND revoked_at IS NULL""", (team_id, activity["id"])).fetchone()
        return dict(name=owner["name"], course=activity["context_title"], active=bool(active), code=code)
