"""Read access to an assistant's anonymized history in Creator and LEGATUS.

An explicit share includes the assistant's history. A course instructor without a
share reads only the activities they teach. LTI dashboard rights are independent.
"""

import time
from contextlib import closing

READ_DAYS = 180


def cutoff(now=None) -> int:
    return int(now or time.time()) - READ_DAYS * 86400


def teaching_filter(p):
    """The activity owner or a recent teacher, unless the LMS changed their role."""
    return f"""(a.owner_email=? OR EXISTS (SELECT 1 FROM {p}activity_instructors i
        WHERE i.activity_id=a.id AND i.creator_user_id=? AND i.verified_at>?))
        AND NOT EXISTS (SELECT 1 FROM {p}lms_instructors t
            JOIN {p}lti_creators u ON u.identity_id=t.identity_id AND u.origin_id=t.origin_id
            WHERE t.activity_id=a.id AND u.creator_user_id=? AND t.active=0)"""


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
              AND {teaching_filter(p)}
            LIMIT 1""", (organization, assistant_id, assistant_id, user.get("email") or user.get("user_email") or "",
                         user["id"], cutoff(), user["id"])).fetchone()
    return row is not None


def explicitly_shared(db, auth, assistant_id: int) -> bool:
    """Check the grant itself. The generic 'shared' label also covers same-org chat."""
    user = auth.user or {}
    org = (auth.organization or {}).get("id")
    if not user.get("id") or not org or user.get("auth_provider") == "team":
        return False
    p = db.table_prefix
    with closing(db.get_connection()) as c:
        return bool(c.execute(f"""SELECT 1 FROM {p}assistant_shares s
            JOIN {p}assistants a ON a.id=s.assistant_id
            JOIN {p}Creator_users u ON u.id=s.shared_with_user_id
            WHERE s.assistant_id=? AND s.shared_with_user_id=?
              AND a.organization_id=? AND u.organization_id=a.organization_id AND u.enabled=1""",
            (assistant_id, user["id"], org)).fetchone())


def _full_access(auth, assistant_id, access):
    from lamb.database_manager import LambDatabaseManager
    if access == "owner" or (access == "org_admin" and auth.is_system_admin):
        return True
    return access in ("shared", "org_admin") and explicitly_shared(LambDatabaseManager(), auth, assistant_id)


def can_inspect(auth, assistant_id: int) -> bool:
    return _full_access(auth, assistant_id, auth.can_access_assistant(assistant_id))


def level(auth, assistant_id: int) -> str:
    """Return full history, taught activities only, aggregate counts or no access."""
    from lamb.database_manager import LambDatabaseManager
    access = auth.can_access_assistant(assistant_id)
    if _full_access(auth, assistant_id, access):
        return "full"
    if teaches(LambDatabaseManager(), auth, assistant_id):
        return "activity"
    if access == "org_admin":
        return "aggregate"
    return "none"


def require_inspection(auth, assistant_id: int):
    """The actual instructions and retrieved material are part of an explicit share."""
    from fastapi import HTTPException
    if not can_inspect(auth, assistant_id):
        raise HTTPException(403, "The assistant owner or an explicit share is required to inspect this test.")
