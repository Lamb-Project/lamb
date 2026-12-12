"""Instructor dashboard projections from native activity chats."""

import json
import time
from lamb.database_manager import LambDatabaseManager
from lamb.native_chat import selected_messages
from lamb.modules.chat.student import database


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
                FROM {p}student_chats c JOIN {p}lti_activity_users u ON u.id=c.activity_user_id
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
        if not activity.get("chat_visibility_enabled"):
            return [], 0
        with database() as (db, p):
            predicate = "u.activity_id=?"
            params = [activity["id"]]
            if assistant_id is not None:
                predicate += " AND c.assistant_id=?"
                params.append(assistant_id)
            if cid is not None:
                predicate += " AND c.id=?"
                params.append(cid)
            sources = f"""FROM {p}student_chats c JOIN {p}lti_activity_users u ON u.id=c.activity_user_id
                JOIN {p}assistants s ON s.id=c.assistant_id WHERE {predicate}"""
            total = db.execute("SELECT COUNT(*) " + sources, params).fetchone()[0]
            fields = """c.id AS chat_id,c.title,c.created_at,c.updated_at,c.archived,s.name AS assistant_name,
                CASE WHEN ? THEN u.user_display_name ELSE NULL END AS student_name,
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
        return [dict(row) for row in rows], total

    def get_dashboard_chats(self, activity, assistant_id=None, page=1, per_page=20):
        rows, total = self._rows(
            activity, assistant_id=assistant_id, page=page, per_page=per_page
        )
        return {"chats": rows, "total": total, "page": page, "per_page": per_page}

    def get_dashboard_chat_detail(self, activity, chat_id):
        rows, _ = self._rows(activity, cid=chat_id)
        if not rows:
            return None
        row = rows[0]
        row["messages"] = [
            {
                "role": m["role"],
                "content": m.get("content", ""),
                "timestamp": m.get("timestamp"),
            }
            for m in selected_messages(json.loads(row.pop("chat")))
        ]
        return row
