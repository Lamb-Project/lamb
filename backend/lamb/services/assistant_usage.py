"""Assistant usage for administrators. Only grouped metadata leaves SQLite."""
from contextlib import closing
import sqlite3

from lamb.teams import PERSONAL_ASSISTANT, team_owner


def assistant_usage(db, organization_id, *, owner=None, all_organizations=False):
    """One read for a verified admin scope. Never infer global access from a missing ID.

    The activity view already de-duplicates a conversation's assistant references.
    Like the analytics stats, count stored history entries including alternate replies.
    A Creator ID and an activity participant ID are separate accounts even if both are
    the same integer. No lookup of a learner identity is necessary.
    """
    if all_organizations:
        if organization_id is not None or owner is not None:
            raise ValueError("Select exactly one organization scope")
        where, params = "1", []
    else:
        if not isinstance(organization_id, int) or organization_id <= 0:
            raise ValueError("Missing organization")
        where, params = "a.organization_id=?", [organization_id]
        if owner is not None:
            where += " AND a.owner=?"
            params.append(owner)
    p = db.table_prefix
    # Malformed legacy JSON should not silently turn an unknown count into zero.
    messages = """CASE WHEN json_valid(c.chat) THEN
        CASE WHEN json_type(c.chat, '$.history.messages') IN ('object','array')
             THEN (SELECT COUNT(*) FROM json_each(c.chat,'$.history.messages')) END END"""
    sql = f"""
        WITH scope AS (
            SELECT a.id, a.name, a.description, a.owner, a.created_at, a.organization_id,
                   org.slug AS organization
            FROM {p}assistants a JOIN {p}organizations org ON org.id=a.organization_id
            WHERE {where} AND {PERSONAL_ASSISTANT}
        ), chats AS (
            SELECT c.assistant_id, 'activity:' || c.user_id AS participant,
                   c.updated_at, {messages} AS message_count
            FROM scope s JOIN {p}activity_chat_reports c ON c.assistant_id=s.id
            JOIN {p}lti_activities act ON act.id=c.activity_id
                AND act.organization_id=s.organization_id AND act.status='active'
            UNION ALL
            SELECT c.assistant_id, 'creator:' || c.user_id, c.updated_at, {messages}
            FROM scope s JOIN {p}lamb_chats c ON c.assistant_id=s.id
            JOIN {p}Creator_users u ON u.id=c.user_id AND u.organization_id=s.organization_id
        ), usage AS (
            SELECT assistant_id, COUNT(*) AS chat_count, COUNT(DISTINCT participant) AS unique_users,
                   CASE WHEN COUNT(message_count)=COUNT(*) THEN SUM(message_count) END AS message_count,
                   MAX(updated_at) AS last_activity
            FROM chats GROUP BY assistant_id
        ), shares AS (
            SELECT sh.assistant_id, COUNT(*) AS share_count
            FROM scope s JOIN {p}assistant_shares sh ON sh.assistant_id=s.id
            JOIN {p}Creator_users u ON u.id=sh.shared_with_user_id AND u.organization_id=s.organization_id
            JOIN {p}Creator_users sender ON sender.id=sh.shared_by_user_id
            GROUP BY sh.assistant_id
        )
        SELECT s.id, s.name, s.description, s.owner, s.created_at, s.organization,
               pub.group_id, (pub.oauth_consumer_name IS NOT NULL AND pub.oauth_consumer_name!='null') AS published,
               COALESCE(sh.share_count,0) AS share_count, COALESCE(t.chat_count,0) AS chat_count,
               COALESCE(t.unique_users,0) AS unique_users, t.last_activity,
               CASE WHEN t.chat_count IS NULL THEN 0 ELSE t.message_count END AS message_count
        FROM scope s LEFT JOIN {p}assistant_publish pub ON pub.assistant_id=s.id
        LEFT JOIN shares sh ON sh.assistant_id=s.id LEFT JOIN usage t ON t.assistant_id=s.id
        ORDER BY s.created_at DESC, s.id DESC
    """
    conn = db.get_connection()
    if conn is None:
        raise sqlite3.OperationalError("Assistant usage unavailable")
    with closing(conn):
        conn.row_factory = sqlite3.Row
        return [{**row, "published": bool(row["published"])} for row in conn.execute(sql, params)]


def add_profile_usage(db, profile):
    """Enrich an authorized administrator's view, leaving the personal profile alone."""
    # The recipient can open an explicit share. Viewing that person's profile
    # as an administrator is a different operation.
    for section in profile.get("shared_with_me", {}).values():
        visible = [item for item in section["items"] if not team_owner(item.get("owner_email"))]
        section.update(items=visible, total=len(visible))
    organization_id = (profile.get("organization") or {}).get("id")
    owner = profile["user"].get("email")
    resource = profile["owned"]["assistants"]
    if not organization_id or not owner or not resource["items"]:
        return
    by_id = {row["id"]: row for row in assistant_usage(db, organization_id, owner=owner)}
    for item in resource["items"]:
        row = by_id.get(item["id"])
        if row:
            for field in ("chat_count", "message_count", "unique_users", "last_activity"):
                item[field] = row[field]
