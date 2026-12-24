"""Team management. A person's identity never comes from a code or a client-supplied user id."""
from contextlib import contextmanager, closing
from dataclasses import dataclass
import base64
import hashlib
import json
import secrets
import sqlite3
import time

from fastapi import HTTPException

from lamb import lti_access
from lamb.teams import TEAM_SUFFIX


@dataclass(frozen=True)
class Actor:
    key: str
    name: str
    kind: str
    user_id: int | None = None
    instance: str | None = None
    activity_id: int | None = None
    subject: str | None = None


def now():
    return int(time.time())


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def lms_actor(instance, subject, name, *, user_id=None, activity_id=None):
    """Call only for verified LMS launches. An activity member cannot become an instructor."""
    if not subject or not str(subject).strip():
        raise HTTPException(403, "Missing LMS identity")
    kind = "student" if activity_id is not None else "instructor"
    from lamb.lti13.store import installation_of
    identity = [kind, installation_of(instance), str(subject), activity_id]
    return Actor("lms:" + digest(json.dumps(identity)), str(name or kind).strip()[:100], kind,
                 user_id, str(instance or "").strip(), activity_id, str(subject))


def person(auth):
    if (getattr(auth, "team", None) or auth.token_payload.get("takeover") is not None
            or auth.user.get("user_type") != "creator"
            or auth.user.get("auth_provider") == "team"):
        raise HTTPException(403, "Use your personal Creator session")
    user_id = auth.user["id"]
    name = auth.user.get("name") or auth.user.get("user_name") or "Creator"
    identity = auth.token_payload.get("lti_identity")
    if isinstance(identity, dict) and identity.get("lms_user_id"):
        return lms_actor(identity.get("lms_instance"), identity["lms_user_id"], name, user_id=user_id)
    return Actor(f"user:{user_id}", name, "creator", user_id)


@contextmanager
def connection(db, *, write=False):
    with closing(db.get_connection()) as c, c:
        c.row_factory = sqlite3.Row
        if write:
            c.execute("BEGIN IMMEDIATE")
        yield c, db.table_prefix


def _user(c, p, actor):
    if actor.user_id is None:
        return None
    row = c.execute(f"""SELECT u.id, u.organization_id, o.config, o.status
          FROM {p}Creator_users u JOIN {p}organizations o ON o.id=u.organization_id
          WHERE u.id=? AND u.enabled=1 AND u.user_type='creator'
            AND COALESCE(u.auth_provider,'password')!='team'""", (actor.user_id,)).fetchone()
    if not row or row["status"] == "suspended":
        raise HTTPException(403, "Creator unavailable")
    return row


def enabled(config):
    return ((config or {}).get("features") or {}).get("teams") is True


def set_enabled(db, org_id, value):
    """Only change the creation switch. Existing Teams keep their work and access."""
    with connection(db, write=True) as (c, p):
        row = c.execute(f"SELECT config FROM {p}organizations WHERE id=?", (org_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Organization not found")
        config = json.loads(row["config"] or "{}")
        config.setdefault("features", {})["teams"] = value is True
        c.execute(f"UPDATE {p}organizations SET config=?,updated_at=? WHERE id=?",
                  (json.dumps(config, ensure_ascii=False), now(), org_id))


def _may_enter(db, actor, org_id):
    return actor.instance is None or lti_access.organization_allowed(db, org_id, actor.instance)


def _unknown():
    return HTTPException(404, "Team not found")


def event(c, p, member, name, resource=None, status=200):
    if member["kind"] == "student":
        c.execute(f"""INSERT INTO {p}workshop_events(student_id,display_name,event,resource,status,created_at)
                     VALUES (?,?,?,?,?,?)""", (member["student_id"], member["display_name"], name, resource, status, now()))
        return
    c.execute(f"""INSERT INTO {p}team_events(team_id,member_id,event,resource,status,created_at)
                  VALUES (?,?,?,?,?,?)""",
              (member["team_id"], member["member_id"], name, resource, status, now()))


def _select(p):
    return f"""SELECT t.id AS team_id, t.organization_id, t.name, o.name AS organization_name,
        m.id AS member_id, m.display_name, CASE WHEN m.co_owner THEN 'owner' ELSE m.role END AS role,
        m.kind, m.activity_id, m.creator_user_id, m.identity_id, m.co_owner
        FROM {p}team_members m JOIN {p}creator_teams t ON t.id=m.team_id
        JOIN {p}organizations o ON o.id=t.organization_id
        JOIN {p}Creator_users u ON u.id=t.id AND u.organization_id=o.id
        WHERE m.removed_at IS NULL AND u.auth_provider='team' AND o.status!='suspended' AND m.kind!='student'
        AND (m.role!='owner' OR EXISTS (SELECT 1 FROM {p}Creator_users owner
             WHERE owner.id=m.creator_user_id AND owner.enabled=1 AND owner.organization_id=t.organization_id))"""


def _public(member):
    return {k: member[k] for k in ("team_id", "name", "organization_id", "organization_name", "member_id", "role")}


def _allowed(db, actor, row):
    # actor_key has already matched. The personal account is only a way into the Team.
    if row["kind"] != actor.kind or actor.kind == "student":
        return False
    if row["creator_user_id"] != actor.user_id:
        if actor.kind != "instructor" or not actor.instance or not row["identity_id"]:
            return False
        if actor.user_id is None and row["creator_user_id"] is not None:
            return False
    return _may_enter(db, actor, row["organization_id"])


def _identify(c, p, actor, org, team_id):
    if actor.kind != "instructor" or not actor.subject or not actor.instance:
        return
    from lamb import lms_identity
    from lamb.lti13.store import installation_of
    oid = lms_identity.assign(c, p, org, installation_of(actor.instance))
    who = lms_identity.instructor(c, p, oid, actor.subject)
    c.execute(f"UPDATE {p}team_members SET identity_id=? WHERE actor_key=? AND team_id=?",
              (who, actor.key, team_id))


def membership(db, c, p, actor, team_id, *, owner=False):
    _user(c, p, actor)
    row = c.execute(_select(p) + " AND m.actor_key=? AND t.id=?", (actor.key, team_id)).fetchone()
    if not row or not _allowed(db, actor, row):
        raise _unknown()
    if owner and row["role"] != "owner":
        raise HTTPException(403, "Only the Team owner may do this")
    return row


def mine(db, actor):
    with connection(db) as (c, p):
        own = _user(c, p, actor)
        can_create = bool(own and enabled(json.loads(own["config"] or "{}"))
                          and _may_enter(db, actor, own["organization_id"]))
        rows = c.execute(_select(p) + " AND m.actor_key=? ORDER BY o.name, t.name, t.id", (actor.key,))
        return {"can_create": can_create, "teams": [
            _public(row) for row in rows if _allowed(db, actor, row)]}


def create(db, actor, name):
    name = name.strip()
    if not name or len(name) > 100 or not name.isprintable():
        raise HTTPException(422, "Enter a Team name of up to 100 characters")
    with connection(db, write=True) as (c, p):
        own = _user(c, p, actor)
        if (not own or actor.kind == "student" or (actor.kind == "instructor" and not actor.instance)
                or not enabled(json.loads(own["config"] or "{}"))
                or not _may_enter(db, actor, own["organization_id"])):
            raise HTTPException(403, "Team creation is off in this organization")
        org = own["organization_id"]
        stamp = now()
        # A non-login owner for the existing resource APIs. No password, role grant or LMS link.
        email = f"team-{secrets.token_hex(16)}{TEAM_SUFFIX}"
        team_id = c.execute(f"""INSERT INTO {p}Creator_users
            (organization_id,user_email,user_name,user_type,user_config,created_at,updated_at,enabled,auth_provider,role)
            VALUES (?,?,?,'creator','{{}}',?,?,0,'team','user')""", (org, email, "Team · " + name, stamp, stamp)).lastrowid
        c.execute(f"INSERT INTO {p}creator_teams(id,organization_id,name,created_at) VALUES (?,?,?,?)",
                  (team_id, org, name, stamp))
        c.execute(f"""INSERT INTO {p}team_members
            (team_id,actor_key,display_name,creator_user_id,kind,role,joined_at)
            VALUES (?,?,?,?,?,'owner',?)""", (team_id, actor.key, actor.name, actor.user_id, actor.kind, stamp))
        _identify(c, p, actor, org, team_id)
        member = membership(db, c, p, actor, team_id)
        event(c, p, member, "created")
        return _public(member)


def details(db, actor, team_id):
    with connection(db) as (c, p):
        member = membership(db, c, p, actor, team_id, owner=True)
        people = c.execute(f"""SELECT id,display_name,kind,role,co_owner,joined_at,activity_id
            FROM {p}team_members WHERE team_id=? AND kind!='student' AND removed_at IS NULL ORDER BY id""", (team_id,))
        current = c.execute(f"""SELECT activity_id,created_at FROM {p}team_invites
            WHERE team_id=? AND revoked_at IS NULL ORDER BY activity_id""", (team_id,))
        return {**_public(member), "members": [dict(m) for m in people], "invitations": [dict(i) for i in current]}


def history(db, actor, team_id, before=None):
    with connection(db) as (c, p):
        membership(db, c, p, actor, team_id, owner=True)
        rows = c.execute(f"""SELECT e.id,e.created_at,e.member_id,m.display_name,e.event,e.resource,e.status
              FROM {p}team_events e JOIN {p}team_members m ON m.id=e.member_id AND m.team_id=e.team_id
              WHERE e.team_id=? AND m.kind!='student' AND (? IS NULL OR e.id<?) ORDER BY e.id DESC LIMIT 100""", (team_id, before, before))
        return [dict(row) for row in rows]


def _rotate(c, p, member, activity_id, revoke):
    stamp = now()
    team_id = member["team_id"]
    c.execute(f"""UPDATE {p}team_invites SET revoked_at=?
        WHERE team_id=? AND activity_id=? AND revoked_at IS NULL""", (stamp, team_id, activity_id))
    event(c, p, member, "invitation_revoked" if revoke else "invitation_created", str(activity_id) if activity_id else None)
    if revoke:
        return None
    raw = base64.b32encode(secrets.token_bytes(10)).decode()
    code = "TEAM-" + "-".join(raw[start:start+4] for start in range(0, 16, 4))
    c.execute(f"""INSERT INTO {p}team_invites(team_id,activity_id,code_digest,created_at)
                  VALUES (?,?,?,?)""", (team_id, activity_id, digest(code), stamp))
    return code


def invite(db, actor, team_id, *, revoke=False):
    with connection(db, write=True) as (c, p):
        member = membership(db, c, p, actor, team_id, owner=True)
        return _rotate(c, p, member, 0, revoke)


def join(db, actor, code):
    """A Team invitation grants staff membership only."""
    failure = HTTPException(400, "This Team code is unavailable")
    if actor.kind == "student" or actor.activity_id:
        raise failure
    with connection(db, write=True) as (c, p):
        _user(c, p, actor)
        item = c.execute(f"""SELECT i.id, i.team_id, t.organization_id FROM {p}team_invites i
            JOIN {p}creator_teams t ON t.id=i.team_id JOIN {p}organizations o ON o.id=t.organization_id
            WHERE i.code_digest=? AND i.activity_id=? AND i.revoked_at IS NULL AND o.status!='suspended'""",
            (digest(code.strip().upper()), actor.activity_id or 0)).fetchone()
        if (not item or not _may_enter(db, actor, item["organization_id"])
                or (actor.kind == "student") != bool(actor.activity_id)):
            raise failure
        team_id = item["team_id"]
        existing = c.execute(f"SELECT * FROM {p}team_members WHERE team_id=? AND actor_key=?",
                             (team_id, actor.key)).fetchone()
        if existing and existing["creator_user_id"] != actor.user_id:
            if actor.kind != "instructor" or not actor.user_id or not existing["identity_id"]:
                raise failure
        if existing and existing["removed_at"] is None:
            return _public(membership(db, c, p, actor, team_id))
        if existing and item["id"] <= existing["blocked_through"]:
            raise failure
        if existing:
            c.execute(f"""UPDATE {p}team_members SET joined_at=?,removed_at=NULL,display_name=?,creator_user_id=?
                         WHERE id=?""", (now(), actor.name, actor.user_id, existing["id"]))
        else:
            c.execute(f"""INSERT INTO {p}team_members
                (team_id,actor_key,display_name,creator_user_id,kind,role,activity_id,joined_at)
                VALUES (?,?,?,?,?,'member',?,?)""",
                (team_id, actor.key, actor.name, actor.user_id, actor.kind, actor.activity_id, now()))
        _identify(c, p, actor, item["organization_id"], team_id)
        member = membership(db, c, p, actor, team_id)
        event(c, p, member, "joined")
        return _public(member)


def set_co_owner(db, actor, team_id, member_id, enabled):
    """The founding owner delegates management to an existing instructor."""
    with connection(db, write=True) as (c, p):
        owner = membership(db, c, p, actor, team_id, owner=True)
        if owner["co_owner"]:
            raise HTTPException(403, "Only the original owner may delegate ownership")
        target = c.execute(f"""SELECT co_owner FROM {p}team_members
            WHERE id=? AND team_id=? AND kind='instructor' AND role='member'
              AND identity_id IS NOT NULL AND removed_at IS NULL""", (member_id, team_id)).fetchone()
        if not target:
            raise _unknown()
        if target["co_owner"] != enabled:
            c.execute(f"UPDATE {p}team_members SET co_owner=? WHERE id=?", (enabled, member_id))
            event(c, p, owner, "promoted" if enabled else "demoted", str(member_id))


def remove(db, actor, team_id, member_id):
    with connection(db, write=True) as (c, p):
        owner = membership(db, c, p, actor, team_id, owner=True)
        if owner["member_id"] == member_id:
            raise HTTPException(409, "A Team must keep its owner")
        changed = c.execute(f"""UPDATE {p}team_members SET removed_at=?,
            blocked_through=(SELECT COALESCE(max(id),0) FROM {p}team_invites WHERE team_id=?)
            WHERE id=? AND team_id=? AND role='member' AND co_owner=0 AND removed_at IS NULL""",
            (now(), team_id, member_id, team_id)).rowcount
        if not changed:
            raise _unknown()
        c.execute(f"DELETE FROM {p}team_sessions WHERE member_id=?", (member_id,))
        event(c, p, owner, "removed_member", str(member_id))
