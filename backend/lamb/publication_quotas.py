"""Publication capacity per Creator. A draft can have an assistant_publish row.

Only the transition to a live publication needs a slot. Check it on the writer's
connection under BEGIN IMMEDIATE so concurrent publishers cannot take the same slot.
"""
from contextlib import closing

import config


class PublicationLimitReached(Exception):
    """The owner has no remaining publication slots."""

    def __init__(self, count, limit):
        super().__init__(f"You have {count} published assistants and a limit of {limit}. "
                         "Unpublish an assistant or ask your administrator to raise your limit.")


def create_tables(cursor, p):
    # A user override belongs to this organization only. Keep both out of user-editable settings.
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}publication_limits (
        organization_id INTEGER NOT NULL REFERENCES {p}organizations(id) ON DELETE CASCADE,
        creator_id INTEGER REFERENCES {p}Creator_users(id) ON DELETE CASCADE,
        max_published_assistants INTEGER NOT NULL CHECK(max_published_assistants>=0),
        UNIQUE(organization_id, creator_id))""")
    cursor.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS {p}publication_org_default
        ON {p}publication_limits(organization_id) WHERE creator_id IS NULL""")


def _select(p):
    return f"""SELECT u.id, u.user_email, u.user_name, u.organization_id, u.user_type,
               (u.role='admin' OR COALESCE(r.role, '') IN ('admin','owner')) AS exempt,
               personal.max_published_assistants AS personal,
               org.max_published_assistants AS org_default,
               (SELECT COUNT(*) FROM {p}assistants a
                JOIN {p}assistant_publish pub ON pub.assistant_id=a.id
                WHERE a.owner=u.user_email AND a.organization_id=u.organization_id
                  AND pub.oauth_consumer_name IS NOT NULL
                  AND pub.oauth_consumer_name != 'null') AS published
        FROM {p}Creator_users u
        LEFT JOIN {p}organization_roles r ON r.organization_id=u.organization_id AND r.user_id=u.id
        LEFT JOIN {p}publication_limits org ON org.organization_id=u.organization_id AND org.creator_id IS NULL
        LEFT JOIN {p}publication_limits personal ON personal.organization_id=u.organization_id AND personal.creator_id=u.id"""


def _status(row):
    uid, email, name, organization_id, user_type, exempt, personal, default, count = row
    if exempt:
        limit, source = None, "exempt"
    elif personal is not None:
        limit, source = personal, "user"
    elif default is not None:
        limit, source = default, "organization"
    else:
        limit, source = config.MAX_PUBLISHED_ASSISTANTS, "system"
    return dict(id=uid, email=email, name=name, organization_id=organization_id, user_type=user_type,
                published_assistants_count=count, max_published_assistants=limit, quota_source=source,
                user_override=personal, organization_default=default, can_publish=limit is None or count < limit)


def for_user(c, p, user_id):
    row = c.execute(_select(p) + " WHERE u.id=?", (user_id,)).fetchone()
    return _status(row) if row else None


def profile(db, user_id):
    """Only the current Creator's count and effective limit are needed in /me."""
    with closing(db.get_connection()) as c:
        info = for_user(c, db.table_prefix, user_id)
    if not info or info["user_type"] != "creator":
        return {}
    return {k: info[k] for k in ("published_assistants_count", "max_published_assistants", "quota_source", "can_publish")}


def check_transition(c, p, assistant_id, consumer):
    if consumer is None or consumer == "null":
        return
    from lamb.assistant_availability import check_publish
    check_publish(c, p, assistant_id)
    row = c.execute(f"""SELECT u.id, pub.oauth_consumer_name FROM {p}assistants a
            JOIN {p}Creator_users u ON u.user_email=a.owner
            LEFT JOIN {p}assistant_publish pub ON pub.assistant_id=a.id
            WHERE a.id=?""", (assistant_id,)).fetchone()
    if not row or (row[1] is not None and row[1] != "null"):
        return
    info = for_user(c, p, row[0])
    if not info["can_publish"]:
        raise PublicationLimitReached(info["published_assistants_count"], info["max_published_assistants"])


def set_limit(c, p, organization_id, user_id, value):
    """The admin transaction has verified both the target and the caller."""
    c.execute(f"DELETE FROM {p}publication_limits WHERE organization_id=? AND creator_id IS ?",
              (organization_id, user_id))
    if value is not None:
        c.execute(f"""INSERT INTO {p}publication_limits
            (organization_id, creator_id, max_published_assistants) VALUES (?,?,?)""",
            (organization_id, user_id, value))


def transfer_policy(c, p, source, destination, creator_id=None):
    """Publication links keep working. New slots use the destination's policy."""
    row = c.execute(f"""SELECT max_published_assistants FROM {p}publication_limits
                        WHERE organization_id=? AND creator_id IS NULL""", (destination,)).fetchone()
    count, = c.execute(f"""SELECT COUNT(*) FROM {p}publication_limits
                           WHERE organization_id=? AND creator_id IS NOT NULL
                             AND (? IS NULL OR creator_id=?)""", (source, creator_id, creator_id)).fetchone()
    return {"destination_limit": row[0] if row else config.MAX_PUBLISHED_ASSISTANTS, "source_overrides": count}


def organization(c, p, organization_id, offset=0, limit=50, search=""):
    row = c.execute(f"""SELECT max_published_assistants FROM {p}publication_limits
                       WHERE organization_id=? AND creator_id IS NULL""", (organization_id,)).fetchone()
    default = row[0] if row else None
    where = " WHERE u.organization_id=? AND u.user_type='creator'"
    args = [organization_id]
    if search.strip():
        where += " AND (instr(lower(u.user_name), lower(?)) > 0 OR instr(lower(u.user_email), lower(?)) > 0)"
        args.extend([search.strip(), search.strip()])
    total = c.execute(f"SELECT COUNT(*) FROM {p}Creator_users u" + where, args).fetchone()[0]
    rows = c.execute(_select(p) + where + " ORDER BY u.user_name COLLATE NOCASE,u.id LIMIT ? OFFSET ?",
                     [*args, limit, offset])
    return dict(organization_default=default, system_default=config.MAX_PUBLISHED_ASSISTANTS,
                max_published_assistants=default if default is not None else config.MAX_PUBLISHED_ASSISTANTS,
                quota_source="organization" if default is not None else "system",
                users=[_status(r) for r in rows], total=total, offset=offset, limit=limit)
