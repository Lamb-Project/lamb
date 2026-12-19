"""An instructor can revise a draft after returning a grade.

Store only the most recent successful release per learner. A group can
have several grade-return destinations and only some of them may succeed.
The student view must never read through to the current editable grade.
"""
import json

# Explicit fields keep future instructor-only columns out of the student response.
GRADE_JSON = """json_object(
    'id',g.id,'file_submission_id',g.file_submission_id,
    'score',g.score,'comment',g.comment,
    'ai_score',g.ai_score,'ai_comment',g.ai_comment,'ai_evaluated_at',g.ai_evaluated_at,
    'created_at',g.created_at,'updated_at',g.updated_at)"""

MIGRATIONS = [
    """CREATE TABLE IF NOT EXISTS mod_file_eval_releases (
        student_submission_id TEXT PRIMARY KEY REFERENCES mod_file_eval_student_submissions(id) ON DELETE CASCADE,
        file_submission_id TEXT NOT NULL REFERENCES mod_file_eval_submissions(id) ON DELETE CASCADE,
        released_at INTEGER NOT NULL,
        grade_json TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_mod_fe_release_file ON mod_file_eval_releases(file_submission_id)",
    # Older LAMB recorded only a flag and a time. Do not copy a later draft
    # or associate a previous file's grade with a replacement.
    f"""INSERT INTO mod_file_eval_releases
            (student_submission_id, file_submission_id, released_at, grade_json)
        SELECT ss.id, fs.id, ss.sent_to_moodle_at, {GRADE_JSON}
          FROM mod_file_eval_student_submissions ss
          JOIN mod_file_eval_submissions fs ON fs.id = ss.file_submission_id AND fs.activity_id = ss.activity_id
          JOIN mod_file_eval_grades g ON g.file_submission_id = fs.id
         WHERE ss.sent_to_moodle = 1 AND ss.sent_to_moodle_at IS NOT NULL
           AND g.score IS NOT NULL AND g.created_at >= fs.uploaded_at
           AND coalesce(g.updated_at, g.created_at) <= ss.sent_to_moodle_at
           AND NOT EXISTS (SELECT 1 FROM mod_file_eval_releases r WHERE r.student_submission_id = ss.id)
    """,
    # A previous release stays visible until this learner's next successful sync.
    """CREATE TRIGGER IF NOT EXISTS mod_fe_mark_changed_grade
       AFTER UPDATE OF score, comment ON mod_file_eval_grades
       WHEN OLD.score IS NOT NEW.score OR OLD.comment IS NOT NEW.comment
       BEGIN
         UPDATE mod_file_eval_student_submissions SET sent_to_moodle = 0
          WHERE file_submission_id = NEW.file_submission_id AND sent_to_moodle = 1;
       END""",
]


def published_grade(conn, student):
    release = conn.execute(
        """SELECT grade_json, released_at FROM mod_file_eval_releases
            WHERE student_submission_id=? AND file_submission_id=?""",
        (student["id"], student["file_submission_id"]),
    ).fetchone()
    # Hide the status of unpublished edits as well as their contents.
    student["sent_to_moodle"] = int(release is not None)
    student["sent_to_moodle_at"] = release["released_at"] if release else None
    return json.loads(release["grade_json"]) if release else None


def current(conn, row, prefix):
    """Match the reviewed work and the exact LMS destination captured for this batch."""
    return conn.execute(
        f"""SELECT 1 FROM mod_file_eval_student_submissions ss
             JOIN mod_file_eval_grades g ON g.file_submission_id=ss.file_submission_id
             JOIN mod_file_eval_learners learner
               ON learner.activity_id=ss.activity_id AND learner.student_id=ss.student_id
             JOIN {prefix}lti_activities activity ON activity.id=ss.activity_id
             LEFT JOIN {prefix}lti13_grade_endpoints endpoint
               ON endpoint.resource_link_id=activity.resource_link_id AND endpoint.student_email=ss.student_id
            WHERE ss.id=? AND ss.file_submission_id=? AND g.score IS ? AND g.comment IS ?
              AND learner.lms_user_id=? AND learner.installation=? AND learner.protocol=?
              AND activity.resource_link_id=?
              AND ((learner.protocol='1.3' AND endpoint.subject=learner.lms_user_id
                    AND endpoint.registration_id=? AND endpoint.deployment_id=? AND endpoint.endpoint=?)
                OR (learner.protocol='1.1' AND activity.lis_outcome_service_url IS ?
                    AND learner.sourcedid IS ? AND ss.lis_result_sourcedid IS ?))""",
        (row["ss_id"], row["file_submission_id"], row["score"], row["comment"],
         row["lms_user_id"], row["installation"], row["protocol"],
         row["resource_link_id"], row["ags_registration"], row["ags_deployment"], row["ags_endpoint"],
         row["outcome_url"], row["lis_result_sourcedid"], row["lis_result_sourcedid"]),
    ).fetchone() is not None


def confirm(conn, row, timestamp, prefix):
    """Record the exact version sent, even if a teacher edited it during the LMS call."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        is_current = current(conn, row, prefix)
        updated = conn.execute(
            """UPDATE mod_file_eval_student_submissions
                  SET sent_to_moodle=?, sent_to_moodle_at=?
                WHERE id=? AND file_submission_id=?""",
            (int(is_current), timestamp, row["ss_id"], row["file_submission_id"]),
        )
        if updated.rowcount != 1:
            return False
        conn.execute(
            """INSERT INTO mod_file_eval_releases
                (student_submission_id, file_submission_id, released_at, grade_json)
               VALUES (?,?,?,?)
               ON CONFLICT(student_submission_id) DO UPDATE SET
                 file_submission_id=excluded.file_submission_id,
                 released_at=excluded.released_at, grade_json=excluded.grade_json""",
            (row["ss_id"], row["file_submission_id"], timestamp, row["grade_json"]),
        )
        return is_current
