"""After an upgrade the global administrator confirms or corrects the LMS LAMB guesses for each organization."""
from contextlib import closing
import json

from lamb import lti_access


def evidence(c, p, org, config):
    """Previous sightings are suggestions. Merge the two historical spellings only."""
    try:
        values = lti_access.locked_instances({'config': json.loads(config or '{}')})
    except (ValueError, AttributeError):
        values = []
    values.extend(r[0] for r in c.execute(f"""SELECT DISTINCT lms_origin FROM {p}lti_activities
        WHERE organization_id=? AND lms_origin!=''""", (org,)))
    values.extend(r[0] for r in c.execute(f"""SELECT DISTINCT r.lms_instance
        FROM {p}lti_creator_code_redemptions r JOIN {p}Creator_users u ON u.id=r.creator_user_id
        WHERE u.organization_id=? AND r.lms_instance!=''""", (org,)))
    found = []
    for value in sorted(set(v.strip() for v in values if v and v.strip()), key=lambda x: (len(x), x)):
        if not any(lti_access.same_instance(value, v) for v in found):
            found.append(value)
    return found


def guess(known, last):
    """The only LMS on record or, with none or several, the last launch refused while waiting."""
    if len(known) == 1:
        return known[0]
    if last and (not known or any(lti_access.same_instance(last, name) for name in known)):
        return last
    return None


def first_pending(db):
    with closing(db.get_connection()) as c:
        return c.execute(f"SELECT id FROM {db.table_prefix}organizations WHERE lms_review!=0 ORDER BY id LIMIT 1").fetchone()


def rows(db):
    p = db.table_prefix
    with closing(db.get_connection()) as c:
        result = []
        for oid, name, config, pending, last, bound in c.execute(f"""SELECT o.id,o.name,o.config,
                o.lms_review,o.lms_last_refused,s.declared_id FROM {p}organizations o
                LEFT JOIN {p}lms_origins s ON o.lms_origin_id=s.id
                WHERE o.lms_review!=0 OR o.lms_origin_id IS NULL OR EXISTS
                (SELECT 1 FROM {p}lms_unlinked u WHERE u.organization_id=o.id)
                ORDER BY o.name COLLATE NOCASE,o.id""").fetchall():
            excluded = [dict(kind=k, id=i, origin=v) for k,i,v in c.execute(f"""SELECT kind,record_id,declared_id
                FROM {p}lms_unlinked WHERE organization_id=? ORDER BY kind,record_id""", (oid,))]
            known = evidence(c,p,oid,config) if pending else []
            result.append(dict(id=oid, name=name, origin=bound, pending=bool(pending or not bound),
                               last=last, known=known, guess=guess(known,last), excluded=excluded))
        return result


def state(db, org):
    p = db.table_prefix
    with closing(db.get_connection()) as c:
        row = c.execute(f"""SELECT l.declared_id,o.lms_review FROM {p}organizations o
            LEFT JOIN {p}lms_origins l ON l.id=o.lms_origin_id WHERE o.id=?""", (org,)).fetchone()
    if not row:
        raise ValueError("Organization not found")
    return row[0], bool(row[1])


def refused(db, name, *, link=None, org=None):
    """After signature, freshness and global policy checks. Suggest a name, never bind it.

    An LTI 1.3 session suggests its installation only for the organizations of its registration."""
    from lamb.lti13.store import installation_of
    if not name or not (link or org):
        return
    try:
        registration = lti_access.registration_of(db, name)
        if registration is not None and org not in registration["organization_ids"]:
            return
        name, = lti_access.validate_instances([installation_of(name, db)])
    except ValueError:
        return
    p = db.table_prefix
    with closing(db.get_connection()) as c, c:
        if not org:
            row = c.execute(f"SELECT organization_id FROM {p}lti_activities WHERE resource_link_id=?", (link,)).fetchone()
            org = row and row[0]
        c.execute(f"UPDATE {p}organizations SET lms_last_refused=? WHERE lms_review!=0 AND id=?", (name, org))


def confirm(db, org, name):
    """Link only records consistent with the chosen origin, inside one transaction."""
    from lamb import lms_identity as ids
    name, = lti_access.validate_instances([name])
    p = db.table_prefix
    with closing(db.get_connection()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(f"""SELECT o.config,o.lms_review,l.declared_id FROM {p}organizations o
            LEFT JOIN {p}lms_origins l ON l.id=o.lms_origin_id WHERE o.id=?""", (org,)).fetchone()
        if not row or (row[2] and (not row[1] or not lti_access.same_instance(name,row[2]))):
            raise ValueError("The organization already has a fixed LMS origin")
        name = row[2] or name
        config = json.loads(row[0] or '{}')
        access = config.setdefault('lti_access', {})
        access['locked_instances'] = [name]
        c.execute(f"""UPDATE {p}organizations SET lms_origin_id=?,lms_review=0,lms_last_refused=NULL,
                     config=? WHERE id=?""", (ids.origin(c,p,name),json.dumps(config),org))

        def exclude(kind, key, declared):
            if declared and not lti_access.same_instance(name, declared):
                c.execute(f"INSERT OR IGNORE INTO {p}lms_unlinked VALUES (?,?,?,?)", (org,kind,key,declared))

        for uid, declared in c.execute(f"""SELECT u.id,r.lms_instance FROM {p}Creator_users u
                JOIN {p}lti_creator_code_redemptions r ON r.creator_user_id=u.id
                WHERE u.organization_id=?""", (org,)).fetchall():
            exclude('creator', uid, declared)
        for aid, declared in c.execute(f"""SELECT id,lms_origin FROM {p}lti_activities
                WHERE organization_id=?""", (org,)).fetchall():
            exclude('activity', aid, declared)
        ids.restore(c,p,org,name)
        if c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (p+"team_members",)).fetchone():
            c.execute(f"""INSERT OR IGNORE INTO {p}lms_unlinked
                SELECT ?, 'member', m.id, x.declared_id FROM {p}team_members m
                JOIN {p}creator_teams t ON t.id=m.team_id
                JOIN {p}lms_unlinked x ON x.kind='creator' AND x.record_id=m.creator_user_id
                WHERE t.organization_id=?""", (org,org))
