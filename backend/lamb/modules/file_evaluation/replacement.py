"""Move a whole class submission or group to its new, ungraded PDF."""
import json

from .publication import GRADE_JSON


class SubmissionReplaced(ValueError):
    """The teacher or background worker held a reference to an earlier file."""


def require_current(conn, file_id):
    if not conn.execute("SELECT 1 FROM mod_file_eval_submissions WHERE id=?", (file_id,)).fetchone():
        raise SubmissionReplaced("Submission changed. Reload and review the current file.")


def move_members(conn, old, new_id, owner_id, sourcedid, student_name):
    """Run inside the upload transaction, after writing the new file record."""
    previous_id = old["id"]
    review = conn.execute(
        f"""SELECT {GRADE_JSON} AS grade_json, coalesce(g.updated_at, g.created_at) AS reviewed_at
              FROM mod_file_eval_grades g WHERE g.file_submission_id=?""", (previous_id,),
    ).fetchone()
    if review:
        conn.execute(
            """INSERT INTO mod_file_eval_previous_reviews
               (file_submission_id, reviewed_file_name, reviewed_at, grade_json) VALUES (?,?,?,?)""",
            (new_id, old["file_name"], review["reviewed_at"], review["grade_json"]),
        )
    else:
        conn.execute("UPDATE mod_file_eval_previous_reviews SET file_submission_id=? WHERE file_submission_id=?",
                     (new_id, previous_id))
    # Every existing learner keeps their identity, group membership and LMS
    # target. Only the uploader may supply a refreshed target for themselves.
    conn.execute(
        """UPDATE mod_file_eval_student_submissions SET file_submission_id=?,
                  sent_to_moodle=0, sent_to_moodle_at=NULL
            WHERE file_submission_id=?""", (new_id, previous_id),
    )
    conn.execute(
        """UPDATE mod_file_eval_student_submissions
              SET lis_result_sourcedid=coalesce(?,lis_result_sourcedid), student_name=coalesce(?,student_name)
            WHERE id=? AND file_submission_id=?""", (sourcedid or None, student_name, owner_id, new_id),
    )
    # Some deployed SQLite connections do not enable FK cascades.
    for table in ("mod_file_eval_attempts", "mod_file_eval_releases", "mod_file_eval_grades",
                  "mod_file_eval_previous_reviews"):
        conn.execute(f"DELETE FROM {table} WHERE file_submission_id=?", (previous_id,))
    conn.execute("DELETE FROM mod_file_eval_submissions WHERE id=?", (previous_id,))


def previous_review(row):
    """Teacher-only display, never read by evaluation or grade return."""
    if row["grade_json"] is None:
        return None
    return {"file_name": row["reviewed_file_name"], "reviewed_at": row["reviewed_at"],
            "grade": json.loads(row["grade_json"])}
