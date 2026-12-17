"""Who reads an activity's conversations through Creator and LEGATUS.

Access design of 13 December 2026: teachers always have access to the conversations of their
activity, with the author hidden when the activity is confidential (decision 11); a teacher of
an activity is whoever the LMS sends with the instructor role (13); existing activities are
covered too (14); access through Creator and LEGATUS lasts 180 days after the teacher's last
entry into that activity as instructor (37).

The LTI dashboard follows the LMS role at each entry. Creator and LEGATUS gave chat content
only to the assistant's owner, so a second instructor of the course read on the dashboard and
was refused by LEGATUS (found by Juanan on 13 December). Now they admit, for that activity's
conversations only:

- the activity's owner, as before;
- a Creator account that entered the activity from the LMS as instructor in the last 180 days
  (``activity_instructors``, written by ``lamb.activity_access.record_launch``).

The assistant's owner keeps the rest: its own Creator chats, and every activity it teaches.
"""
import time
from contextlib import closing

READ_DAYS = 180


def cutoff(now=None) -> int:
    return int(now or time.time()) - READ_DAYS * 86400


def teaches(db, auth, assistant_id: int) -> bool:
    """Whether this Creator user teaches an active activity that uses the assistant."""
    p = db.table_prefix
    user = auth.user or {}
    organization = (auth.organization or {}).get("id")
    if not user.get("id") or organization is None:
        return False
    with closing(db.get_connection()) as c:
        row = c.execute(f"""SELECT 1 FROM {p}lti_activities a
            WHERE a.organization_id=? AND a.status='active'
              AND (EXISTS (SELECT 1 FROM {p}lti_activity_assistants b WHERE b.activity_id=a.id AND b.assistant_id=?)
                   OR EXISTS (SELECT 1 FROM {p}activity_chat_reports r WHERE r.activity_id=a.id AND r.assistant_id=?))
              AND (a.owner_email=? OR EXISTS (SELECT 1 FROM {p}activity_instructors i
                   WHERE i.activity_id=a.id AND i.creator_user_id=? AND i.verified_at>?))
            LIMIT 1""", (organization, assistant_id, assistant_id, user.get("email") or user.get("user_email") or "",
                         user["id"], cutoff())).fetchone()
    return row is not None


def level(auth, assistant_id: int) -> str:
    """'full' (owner, system administrator), 'activity' (a teacher of an activity that uses it:
    those activities' conversations only), 'aggregate' (organization administrator: counts only),
    or 'none'."""
    from lamb.database_manager import LambDatabaseManager
    access = auth.can_access_assistant(assistant_id)
    if access == "owner" or (access == "org_admin" and auth.is_system_admin):
        return "full"
    if teaches(LambDatabaseManager(), auth, assistant_id):
        return "activity"
    if access == "org_admin":
        return "aggregate"
    return "none"
