"""One participant per LMS user and activity.

Access design of 13 December 2026, decision 17: a participant is the LMS user id inside one
activity. Releases with Open WebUI named a participant after the username, so a change of an
activity's privacy setting in the LMS left one person with two lines (24 such pairs on
lamb.upc.edu, all teachers). At the upgrade the lines of one person become one, and every
conversation of either line belongs to it (Juanan's acceptance test: both histories are
recovered). The lines merged away are kept as aliases, so that the offline import of old
conversations still finds where a conversation of either line belongs.
"""
import time


def _exists(cursor, name):
    return cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _columns(cursor, table):
    return {r[1] for r in cursor.execute(f"PRAGMA table_info({table})")}


def migrate(cursor, p):
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}participant_aliases (
        alias_id INTEGER PRIMARY KEY,
        participant_id INTEGER NOT NULL,
        activity_id INTEGER NOT NULL,
        owi_user_id TEXT,
        merged_at INTEGER NOT NULL)""")
    cursor.execute(f"CREATE INDEX IF NOT EXISTS {p}participant_aliases_owi ON {p}participant_aliases(owi_user_id)")
    if not _exists(cursor, f"{p}lti_activity_users"):
        return
    merge_doubles(cursor, p)


def merge_doubles(cursor, p) -> int:
    """Merge the lines of each LMS user that appears more than once in an activity. Returns
    how many lines were merged away."""
    columns = _columns(cursor, f"{p}lti_activity_users")
    needed = {"id", "activity_id", "lms_user_id", "user_name", "user_display_name", "owi_user_id",
              "consent_given_at", "last_access_at", "access_count", "created_at"}
    if not needed <= columns:
        return 0
    instructor = "is_instructor" if "is_instructor" in columns else "0"
    groups = cursor.execute(f"""SELECT activity_id, lms_user_id FROM {p}lti_activity_users
        WHERE lms_user_id IS NOT NULL AND lms_user_id != ''
        GROUP BY activity_id, lms_user_id HAVING COUNT(*) > 1""").fetchall()
    merged, now = 0, int(time.time())
    indexed = _exists(cursor, f"{p}activity_conversations")
    paced = _exists(cursor, f"{p}student_turns")
    for activity_id, lms_user_id in groups:
        lines = cursor.execute(f"""SELECT id, user_name, user_display_name, owi_user_id, consent_given_at,
                last_access_at, access_count, {instructor}
            FROM {p}lti_activity_users WHERE activity_id=? AND lms_user_id=?
            ORDER BY (user_name != '' AND user_name != lms_user_id) DESC,
                     COALESCE(last_access_at, created_at, 0) DESC, id DESC""", (activity_id, lms_user_id)).fetchall()
        keep, others = lines[0], lines[1:]
        named = lambda value: value and value != lms_user_id          # noqa: E731
        display = keep[2] if named(keep[2]) else next((l[2] for l in others if named(l[2])), keep[2])
        username = keep[1] if named(keep[1]) else next((l[1] for l in others if named(l[1])), keep[1])
        consents = [l[4] for l in lines if l[4]]
        accesses = [l[5] for l in lines if l[5]]
        sets = ["user_name=?", "user_display_name=?", "consent_given_at=?", "last_access_at=?", "access_count=?"]
        values = [username, display, min(consents) if consents else None, max(accesses) if accesses else None,
                  sum(l[6] or 0 for l in lines)]
        if instructor != "0":
            sets.append("is_instructor=?")
            values.append(max(l[7] or 0 for l in lines))
        cursor.execute(f"UPDATE {p}lti_activity_users SET {', '.join(sets)} WHERE id=?", (*values, keep[0]))
        for line in others:
            if indexed:
                cursor.execute(f"UPDATE {p}activity_conversations SET activity_user_id=? WHERE activity_user_id=?", (keep[0], line[0]))
            if paced:
                cursor.execute(f"UPDATE {p}student_turns SET activity_user_id=? WHERE activity_user_id=?", (keep[0], line[0]))
            cursor.execute(f"INSERT OR REPLACE INTO {p}participant_aliases VALUES (?,?,?,?,?)",
                           (line[0], keep[0], activity_id, line[3], now))
            cursor.execute(f"DELETE FROM {p}lti_activity_users WHERE id=?", (line[0],))
            merged += 1
    return merged


def participant_for_alias(cursor, p, owi_user_id):
    """The participant a line merged away now belongs to, found by its Open WebUI account id."""
    if not owi_user_id or not _exists(cursor, f"{p}participant_aliases"):
        return None
    row = cursor.execute(f"SELECT participant_id FROM {p}participant_aliases WHERE owi_user_id=? ORDER BY alias_id",
                         (owi_user_id,)).fetchall()
    return row[0][0] if len(row) == 1 else None
