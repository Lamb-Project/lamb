"""LMS identities, activity references and unambiguous legacy links.

Call the write helpers only in the caller's transaction after verifying the launch
and the organization's policy. Only an instructor can acquire a persistent identity.
"""
from contextlib import closing
import hashlib
import json
import time

from lamb import lti_accounts, lti_access


class OtherOrigin(ValueError):
    """The organization belongs to an LMS with another name."""


def recorded_name(c, p, name):
    """Match the two forms stored by the November builds without treating arbitrary URLs as hosts."""
    if not name:
        return name
    other = name[8:] if name.startswith("https://") else "https://" + name
    rows = c.execute(f"SELECT declared_id FROM {p}lms_origins WHERE declared_id IN (?,?)", (name, other)).fetchall()
    return rows[0][0] if len(rows) == 1 else name


def origin(c, p, name):
    name = recorded_name(c, p, name)
    if not name or not name.strip():
        raise ValueError("This LMS must supply its installation identifier")
    c.execute(f"INSERT INTO {p}lms_origins(declared_id) VALUES (?) ON CONFLICT DO NOTHING", (name,))
    return c.execute(f"SELECT id FROM {p}lms_origins WHERE declared_id=?", (name,)).fetchone()[0]


def check(c, p, org, name):
    """The organization's LMS, or None before its first LTI entry."""
    row = c.execute(f"""SELECT l.declared_id FROM {p}organizations o
        LEFT JOIN {p}lms_origins l ON l.id=o.lms_origin_id WHERE o.id=?""", (org,)).fetchone()
    if not row:
        raise ValueError("Organization not found.")
    if row[0] and not lti_access.same_instance(row[0], name):
        raise OtherOrigin("This LMS is not connected to the organization.")
    return row[0]


def assign(c, p, org, name):
    """The first LTI entry sets the organization's LMS and links what it already had. It stays set."""
    current = check(c, p, org, name)
    oid = origin(c, p, current or name)
    if not current:
        c.execute(f"UPDATE {p}organizations SET lms_origin_id=? WHERE id=?", (oid, org))
        link_existing(c, p, org, oid, name)
    return oid


def instructor(c, p, oid, subject):
    c.execute(f"""INSERT INTO {p}lms_identities(origin_id,lms_user_id) VALUES (?,?)
        ON CONFLICT(origin_id,lms_user_id) DO NOTHING""", (oid, subject))
    return c.execute(f"SELECT id FROM {p}lms_identities WHERE origin_id=? AND lms_user_id=?",
                     (oid, subject)).fetchone()[0]


def known(db, instance, subject):
    """The number of the instructor of a verified launch, when LAMB already has it. Writes nothing."""
    from lamb.lti13.store import installation_of
    if not instance or not subject:
        return None
    p = db.table_prefix
    try:
        name = installation_of(instance, db)
    except ValueError:
        return None
    with closing(db.get_connection()) as c:
        row = c.execute(f"""SELECT i.id FROM {p}lms_identities i JOIN {p}lms_origins o ON o.id=i.origin_id
            WHERE o.declared_id=? AND i.lms_user_id=?""", (recorded_name(c, p, name), str(subject))).fetchone()
    return row and row[0]


def creator(c, p, org, name, subject, uid):
    oid = assign(c, p, org, name)
    who = instructor(c, p, oid, subject)
    c.execute(f"""INSERT INTO {p}lti_creators(creator_user_id,organization_id,origin_id,identity_id)
        VALUES (?,?,?,?) ON CONFLICT(creator_user_id) DO NOTHING""", (uid, org, oid, who))
    if not c.execute(f"SELECT 1 FROM {p}lti_creators WHERE creator_user_id=? AND identity_id=? AND organization_id=?",
                     (uid, who, org)).fetchone():
        raise ValueError("The instructor account belongs to a different LMS identity")
    # Keep the optional host-account reference for sharing and publishing. The
    # membership itself continues to belong to the same instructor identity.
    if c.execute("SELECT 1 FROM sqlite_master WHERE name=? AND type='table'", (p+"team_members",)).fetchone():
        c.execute(f"""UPDATE {p}team_members SET creator_user_id=?
            WHERE identity_id=? AND creator_user_id IS NULL
              AND team_id IN (SELECT id FROM {p}creator_teams WHERE organization_id=?)""", (uid, who, org))
    return who


def enter(db, instance, subject):
    """Set the LMS of the organizations where this instructor already has an account and nobody has entered yet."""
    from lamb.lti13.store import installation_of
    p = db.table_prefix
    with closing(db.get_connection()) as c:
        orgs = [row[0] for row in c.execute(f"""SELECT DISTINCT u.organization_id FROM {p}Creator_users u
            JOIN {p}organizations o ON o.id=u.organization_id WHERE o.lms_origin_id IS NULL
            AND u.auth_provider='lti_creator' AND u.enabled=1 AND u.lti_user_id=?""", (str(subject or ""),))]
    for org in orgs:
        if lti_access.organization_allowed(db, org, instance):
            with closing(db.get_connection()) as c, c:
                c.execute("BEGIN IMMEDIATE")
                assign(c, p, org, installation_of(instance, db))


def accounts(db, name, subject):
    p = db.table_prefix
    if not name or not subject:
        return []
    with closing(db.get_connection()) as c:
        name = recorded_name(c, p, name)
        cur = c.execute(f"""SELECT u.id,u.organization_id,u.user_email,u.user_name,u.user_type,
                   u.enabled,u.lti_user_id,u.auth_provider
            FROM {p}lms_origins o JOIN {p}lms_identities i ON i.origin_id=o.id
            JOIN {p}lti_creators x ON x.identity_id=i.id
            JOIN {p}Creator_users u ON u.id=x.creator_user_id AND u.organization_id=x.organization_id
            JOIN {p}organizations g ON g.id=x.organization_id
            WHERE o.declared_id=? AND i.lms_user_id=? AND u.enabled=1 AND u.auth_provider='lti_creator'
                  AND u.role!='admin' AND u.lti_user_id=i.lms_user_id ORDER BY u.id""", (name, subject))
        return [dict(zip([col[0] for col in cur.description], row)) for row in cur]


def external(c, p, key):
    if key.startswith("lti13_"):
        row = c.execute(f"SELECT external_id FROM {p}lti13_objects WHERE id=? AND kind='resource'", (key,)).fetchone()
        if row:
            return row[0]
    if key.startswith("lti11.") and key.count(".") >= 2 and len(key.split(".", 2)[1]) == 64:
        return key.split(".", 2)[2]
    return key


def resolve(c, p, name, link):
    name = recorded_name(c, p, name)
    row = c.execute(f"""SELECT a.resource_link_id FROM {p}lms_activities x
             JOIN {p}lti_activities a ON a.id=x.activity_id
             JOIN {p}lms_origins l ON l.id=x.origin_id
             WHERE l.declared_id=? AND x.lms_link_id=?""", (name, link)).fetchone()
    return row[0] if row else None


def unassigned(c, p, link):
    """The organization of this older activity, when no LMS has entered it yet."""
    row = c.execute(f"""SELECT o.id FROM {p}lti_activities a JOIN {p}organizations o ON o.id=a.organization_id
        WHERE a.resource_link_id=? AND o.lms_origin_id IS NULL""", (link,)).fetchone()
    return row[0] if row else None


def legacy_key(c, p, name, link):
    # Old course links keep their internal key, even when two LMSs both send "57".
    name = recorded_name(c, p, name)
    match = resolve(c, p, name, link)
    if match:
        return match
    alias = "lti11." + hashlib.sha256(name.encode()).hexdigest() + "." + link
    if link.startswith("lti11."):
        # A platform may send text that looks like an internal alias. Only
        # resolve() above can match an existing mapping for such a link.
        return alias
    row = c.execute(f"""SELECT COALESCE(l.declared_id,a.lms_origin,'') FROM {p}lti_activities a
        JOIN {p}organizations o ON o.id=a.organization_id LEFT JOIN {p}lms_origins l ON l.id=o.lms_origin_id
        WHERE a.resource_link_id=?""", (link,)).fetchone()
    if not row:
        return None
    return link if not row[0] or lti_access.same_instance(row[0], name) else alias


def bind_activity(c, p, aid, org, oid, key, owner, by=None):
    c.execute(f"""INSERT INTO {p}lms_activities
        (activity_id,organization_id,origin_id,lms_link_id,owner_id,configured_by)
        VALUES (?,?,?,?,?,?) ON CONFLICT(activity_id) DO UPDATE
            SET configured_by=COALESCE(configured_by,excluded.configured_by)
        ON CONFLICT DO NOTHING""",
        (aid, org, oid, external(c, p, key), owner, by))


def link_existing(c, p, org, oid, name):
    """Link the accounts, activities and Team members the organization had before its first entry."""
    for uid, subject in c.execute(f"""SELECT id,lti_user_id FROM {p}Creator_users
        WHERE organization_id=? AND auth_provider='lti_creator' AND role!='admin' AND length(trim(lti_user_id))>0
        AND lti_user_id NOT IN (SELECT lti_user_id FROM {p}Creator_users WHERE organization_id=?
            AND lti_user_id IS NOT NULL GROUP BY lti_user_id HAVING count(*)>1)""", (org, org)).fetchall():
        creator(c, p, org, name, subject, uid)
    for aid, key, owner, kind, config in c.execute(f"""SELECT a.id,a.resource_link_id,u.id,
            a.activity_type,a.setup_config FROM {p}lti_activities a
            LEFT JOIN {p}Creator_users u ON u.user_email=a.owner_email AND u.organization_id=a.organization_id
            WHERE a.organization_id=?""", (org,)).fetchall():
        if kind == "teams":
            try:
                team = json.loads(config or "{}").get("team_id")
            except (ValueError, AttributeError):
                team = None
            if type(team) is not int or not c.execute(
                    f"SELECT 1 FROM {p}creator_teams WHERE id=? AND organization_id=?", (team, org)).fetchone():
                continue
            owner = team
        bind_activity(c, p, aid, org, oid, key, owner)
    c.execute(f"""INSERT INTO {p}lms_instructors(activity_id,origin_id,identity_id,verified_at)
         SELECT h.activity_id,x.origin_id,x.identity_id,h.verified_at FROM {p}activity_instructors h
         JOIN {p}lms_activities a ON a.activity_id=h.activity_id
         JOIN {p}lti_creators x ON x.creator_user_id=h.creator_user_id AND x.organization_id=a.organization_id
         WHERE a.organization_id=? ON CONFLICT DO NOTHING""", (org,))
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (p+"team_members",)).fetchone():
        for member, old, identity, subject in c.execute(f"""SELECT m.id,m.actor_key,i.id,i.lms_user_id
            FROM {p}team_members m JOIN {p}creator_teams t ON t.id=m.team_id
            JOIN {p}lti_creators x ON x.creator_user_id=m.creator_user_id JOIN {p}lms_identities i ON i.id=x.identity_id
            WHERE t.organization_id=? AND i.origin_id=? AND m.kind='instructor'""", (org, oid)).fetchall():
            if old == actor_key(name, subject):
                c.execute(f"UPDATE {p}team_members SET identity_id=? WHERE id=?", (identity, member))


def actor_key(name, subject):
    return "lms:" + hashlib.sha256(json.dumps(["instructor", name, str(subject), None]).encode()).hexdigest()


def record(c, p, activity, name, subject, display, *, teaching, setup=False, team=None):
    """Keep student records local to the activity, even for an instructor elsewhere."""
    org, aid = activity["organization_id"], activity["id"]
    oid = assign(c, p, org, name)
    owner = c.execute(f"""SELECT id,auth_provider FROM {p}Creator_users
        WHERE organization_id=? AND user_email=?""", (org, activity.get("owner_email"))).fetchone()
    saved = c.execute(f"""SELECT x.owner_id FROM {p}lms_activities x JOIN {p}Creator_users t ON t.id=x.owner_id AND t.auth_provider='team'
        WHERE x.activity_id=? AND t.organization_id=?""", (aid, org)).fetchone()
    if saved:
        team = saved[0]
    elif owner and owner[1] == "team":
        team = owner[0]
    who = instructor(c, p, oid, subject) if teaching else None
    bind_activity(c, p, aid, org, oid, activity["resource_link_id"], team or (owner and owner[0]), who if setup else None)
    if not teaching:
        # A new learner launch supersedes a teaching session on this link only.
        # Keep the verified identity, Team membership and other classes intact.
        c.execute(f"""UPDATE {p}lms_instructors SET active=0
            WHERE activity_id=? AND origin_id=? AND identity_id=(
                SELECT id FROM {p}lms_identities WHERE origin_id=? AND lms_user_id=?)""",
            (aid, oid, oid, subject))
        c.execute(f"""INSERT INTO {p}lms_students(activity_id,lms_user_id) VALUES (?,?)
                    ON CONFLICT(activity_id,lms_user_id) DO NOTHING""", (aid, subject))
        return
    now = int(time.time())
    c.execute(f"""INSERT INTO {p}lms_instructors(activity_id,origin_id,identity_id,verified_at)
        VALUES (?,?,?,?) ON CONFLICT(activity_id,identity_id)
        DO UPDATE SET verified_at=excluded.verified_at, active=1""", (aid, oid, who, now))
    if team:
        join_team(c, p, team, who, name, subject, display, now)
    elif owner and owner[1] == "lti_creator" and not setup:
        personal(c, p, org, name, subject, display, now)
    # Legacy reports still use this projection. Include accounts first acquired
    # during this very launch, without granting an account to Team-only teachers.
    c.execute(f"""INSERT INTO {p}activity_instructors(activity_id,creator_user_id,verified_at)
        SELECT ?,x.creator_user_id,? FROM {p}lti_creators x
        JOIN {p}Creator_users u ON u.id=x.creator_user_id
        WHERE x.organization_id=? AND x.identity_id=? AND u.enabled=1
        ON CONFLICT(activity_id,creator_user_id) DO UPDATE SET verified_at=excluded.verified_at""",
        (aid, now, org, who))


def personal(c, p, org, name, subject, display, now):
    from lamb.lti_onboarding import _generated_email
    row = c.execute(f"""SELECT id,auth_provider,enabled,role FROM {p}Creator_users
        WHERE organization_id=? AND lti_user_id=?""", (org, subject)).fetchone()
    if row:
        if row[1] != "lti_creator" or not row[2] or row[3] == "admin":
            return
        uid = row[0]
    else:
        slug = c.execute(f"SELECT slug FROM {p}organizations WHERE id=?", (org,)).fetchone()[0]
        email = _generated_email({"slug": slug}, subject)
        uid = lti_accounts.create_member(c, p, org, subject, email, display or "Instructor", now)
    creator(c, p, org, name, subject, uid)


def join_team(c, p, team, who, name, subject, display, now):
    key = actor_key(name, subject)
    local = c.execute(f"""SELECT x.creator_user_id FROM {p}lti_creators x
        JOIN {p}creator_teams t ON t.organization_id=x.organization_id
        WHERE t.id=? AND x.identity_id=?""", (team, who)).fetchone()
    uid = local[0] if local else None
    old = c.execute(f"""SELECT id,removed_at FROM {p}team_members WHERE team_id=? AND
        (identity_id=? OR actor_key=?) AND kind='instructor'""", (team, who, key)).fetchone()
    if old:
        c.execute(f"UPDATE {p}team_members SET identity_id=?,creator_user_id=COALESCE(?,creator_user_id),removed_at=NULL WHERE id=?",
                  (who, uid, old[0]))
        if old[1] is None:
            return
        mid = old[0]
    else:
        mid = c.execute(f"""INSERT INTO {p}team_members
            (team_id,actor_key,display_name,kind,role,joined_at,identity_id,creator_user_id)
            VALUES (?,?,?,'instructor','member',?,?,?)""", (team, key, display or "Instructor", now, who, uid)).lastrowid
    c.execute(f"""INSERT INTO {p}team_events(team_id,member_id,event,status,created_at)
        VALUES (?,?,'joined',200,?)""", (team, mid, now))
