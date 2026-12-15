"""Instructor dashboard projections from native activity chats."""

import json
import time
from lamb.database_manager import LambDatabaseManager
from lamb.native_chat import file_counts, transcript
from lamb.modules.chat.student import database


def dashboard_source(p, activity, assistant_id=None, cid=None):
    """Use exactly the dashboard's participants and assistants for lists, details and exports."""
    predicate = "u.activity_id=?"
    params = [activity["id"]]
    if assistant_id is not None:
        predicate += " AND c.assistant_id=?"
        params.append(assistant_id)
    if cid is not None:
        predicate += " AND c.id=?"
        params.append(cid)
    sources = f"""FROM {p}activity_conversations ac JOIN {p}conversations c ON c.id=ac.conversation_id
        JOIN {p}lti_activity_users u ON u.id=ac.activity_user_id
        JOIN {p}assistants s ON s.id=c.assistant_id WHERE {predicate}"""
    return sources, params


def export_dashboard_chats(db, activity, claims, assistant_id):
    from lamb.services.chat_csv import ChatCSV

    sources, params = dashboard_source(db.table_prefix, activity, assistant_id)
    identify = bool(activity.get("identify_chat_originator"))
    fields = """SELECT c.id, ac.title, c.created_at, c.updated_at, c.chat, c.assistant_id,
                       s.name AS assistant_name,
                       COALESCE(CASE WHEN ? THEN NULLIF(u.user_display_name, '') END, 'Student') AS user_label """
    actor = claims.get("activity_creator_id")
    return ChatCSV(db, fields + sources, [identify, *params], name=activity.get("activity_name") or "activity",
                   organization_id=activity["organization_id"], actor_id=actor,
                   lti_user_id=None if actor is not None else claims["lti_lms_user_id"],
                   target_type="activity", target_id=activity["id"],
                   filters={"assistant_id": assistant_id, "identify_chat_originator": identify})


def page_labels(raw):
    """Expose the instructor's labels only. The prompt, filters and page text stay private."""
    if not raw:
        return []
    try:
        labels = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(labels, list) or len(labels) > 100:
        return []
    return [{k: item[k] for k in ("alias", "title", "number", "revision")} for item in labels
            if isinstance(item, dict)
            and all(type(item.get(k)) is int and 0 < item[k] < 2**53 for k in ("number", "revision"))
            and all(isinstance(item.get(k), str) and 0 < len(item[k]) <= 120 and item[k].isprintable()
                    for k in ("alias", "title"))]


class ChatModuleService:
    def __init__(self):
        self.db_manager = LambDatabaseManager()

    def get_dashboard_stats(self, activity):
        aid = activity["id"]
        with database() as (db, p):
            students = db.execute(
                f"""SELECT COUNT(*), COUNT(CASE WHEN last_access_at>=? THEN 1 END)
                FROM {p}lti_activity_users WHERE activity_id=? AND is_instructor=0""",
                (int(time.time()) - 7 * 86400, aid),
            ).fetchone()
            results = db.execute(
                f"""SELECT c.assistant_id, COUNT(*),
                SUM((SELECT COUNT(*) FROM json_each(c.chat,'$.history.messages')))
                FROM {p}activity_conversations ac JOIN {p}conversations c ON c.id=ac.conversation_id
                JOIN {p}lti_activity_users u ON u.id=ac.activity_user_id
                WHERE u.activity_id=? GROUP BY c.assistant_id""",
                (aid,),
            ).fetchall()
        counts = {r[0]: (r[1], r[2]) for r in results}
        assistants = self.db_manager.get_activity_assistants(aid)
        for item in assistants:
            item["chat_count"], item["message_count"] = counts.get(item["id"], (0, 0))
        return {
            "total_students": students[0],
            "active_last_7d": students[1],
            "total_chats": sum(r[1] for r in results),
            "total_messages": sum(r[2] for r in results),
            "assistants": assistants,
        }

    def _rows(self, activity, assistant_id=None, cid=None, page=1, per_page=20):
        with database() as (db, p):
            sources, params = dashboard_source(p, activity, assistant_id, cid)
            total = db.execute("SELECT COUNT(*) " + sources, params).fetchone()[0]
            fields = f"""c.id AS chat_id,ac.title AS title,c.created_at,c.updated_at,ac.archived AS archived,s.name AS assistant_name,
                CASE WHEN ? THEN u.user_display_name ELSE NULL END AS student_name,
                (SELECT CASE WHEN json_valid(r.definition) THEN json_extract(r.definition,'$.assigned_pages') END
                    FROM {p}conversation_prompts r WHERE r.chat_id=c.id AND r.assistant_id=c.assistant_id
                    AND r.owner=CAST(c.key_id AS TEXT) AND r.organization_id=s.organization_id) AS page_receipt,
                (SELECT COUNT(*) FROM json_each(c.chat,'$.history.messages')) AS message_count"""
            if cid is not None:
                fields += ",c.chat"
            rows = db.execute(
                "SELECT "
                + fields
                + " "
                + sources
                + " ORDER BY c.updated_at DESC,c.id LIMIT ? OFFSET ?",
                [
                    bool(activity.get("identify_chat_originator")),
                    *params,
                    per_page,
                    (page - 1) * per_page,
                ],
            ).fetchall()
            rows = [dict(row) for row in rows]
            for row in rows:
                pages = page_labels(row.pop("page_receipt"))
                if pages:
                    row["assigned_pages"] = pages
            if cid is not None and rows:
                counts = file_counts(db.execute, p, cid)
                rows[0]["messages"] = transcript(json.loads(rows[0].pop("chat")), counts=counts)
        return rows, total

    def get_dashboard_chats(self, activity, assistant_id=None, page=1, per_page=20):
        rows, total = self._rows(
            activity, assistant_id=assistant_id, page=page, per_page=per_page
        )
        return {"chats": rows, "total": total, "page": page, "per_page": per_page}

    def get_dashboard_chat_detail(self, activity, chat_id):
        rows, _ = self._rows(activity, cid=chat_id)
        return rows[0] if rows else None
