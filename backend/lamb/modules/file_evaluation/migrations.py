"""
Database migrations for the file_evaluation module.

Ordinary startup statements are idempotent. The one-time legacy activity
reference repair runs only for affected deployments.
"""

import re
import sqlite3

from . import publication

from lamb.logging_config import get_logger

logger = get_logger(__name__, component="FILE_EVAL")


class AssessmentSchemaError(RuntimeError):
    """Startup cannot resolve an assessment schema without risking stored work."""


_SUBMISSIONS = "mod_file_eval_submissions"
_STUDENTS = "mod_file_eval_student_submissions"
_GRADES = "mod_file_eval_grades"


def _quoted(name):
    return '"' + name.replace('"', '""') + '"'


def _exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=? COLLATE NOCASE",
                      (name,)).fetchone() is not None


def _wrong_targets(db, expected):
    wrong = []
    for table in (_SUBMISSIONS, _STUDENTS):
        parents = [fk[2].lower() for fk in db.execute(f'PRAGMA foreign_key_list({_quoted(table)})')
                   if fk[3].lower() == 'activity_id']
        if not parents or parents == [expected.lower()]:
            continue
        if parents != ["lti_activities"]:
            raise AssessmentSchemaError("Unexpected assessment activity reference. Verify the database prefix.")
        wrong.append(table)
    return wrong


def _verify_parent(db, expected):
    if not _exists(db, expected):
        raise AssessmentSchemaError("The configured activity table is missing. Verify the database prefix.")
    for table in (_SUBMISSIONS, _STUDENTS):
        if not _exists(db, table) or not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            continue
        if _exists(db, "lti_activities"):
            raise AssessmentSchemaError("Two activity tables exist. Verify the source of the assessment records.")
        unknown = db.execute(f"""
            SELECT 1 FROM {table} AS record
            LEFT JOIN {_quoted(expected)} AS activity ON activity.id = record.activity_id
            WHERE activity.id IS NULL OR activity.activity_type IS NOT 'file_evaluation' LIMIT 1
        """).fetchone()
        if unknown:
            raise AssessmentSchemaError("An assessment lacks a matching file evaluation activity.")
    if _exists(db, _STUDENTS) and _exists(db, _SUBMISSIONS):
        conflict = db.execute(f"""
            SELECT 1 FROM {_STUDENTS} AS member JOIN {_SUBMISSIONS} AS upload
            ON upload.id = member.file_submission_id
            WHERE member.activity_id IS NOT upload.activity_id LIMIT 1
        """).fetchone()
        if conflict:
            raise AssessmentSchemaError("A student and submission refer to different activities.")


def _identifier_pattern(name):
    word = re.escape(name)
    return rf'(?:"{word}"|\[{word}\]|`{word}`|{word})'


def _rebuild(db, table, expected):
    """Preserve the deployed columns, constraints, row IDs, custom indexes and triggers."""
    old = _quoted(table)
    new = _quoted(table + "_prefix_repair")
    ddl = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
    # Only rewrite the two known identifier positions. Unknown DDL must roll back.
    header = rf"^\s*CREATE\s+TABLE\s+{_identifier_pattern(table)}\s*(?=\()"
    ddl, tables = re.subn(header, lambda _: f"CREATE TABLE {new} ", ddl, flags=re.I)
    parent = rf"\bREFERENCES\s+{_identifier_pattern('lti_activities')}\s*(?=\()"
    ddl, parents = re.subn(parent, lambda _: f"REFERENCES {_quoted(expected)}", ddl, flags=re.I)
    if tables != 1 or parents != 1:
        raise AssessmentSchemaError("Unrecognized assessment table definition.")
    objects = db.execute("""
        SELECT sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index', 'trigger') AND sql IS NOT NULL
    """, (table,)).fetchall()
    columns = [row[1] for row in db.execute(f"PRAGMA table_xinfo({old})") if not row[6]]
    if not columns or "rowid" in {column.lower() for column in columns}:
        raise AssessmentSchemaError("Unrecognized assessment columns.")
    selection = "rowid, " + ", ".join(map(_quoted, columns))
    db.execute(ddl)
    db.execute(f"INSERT INTO {new} ({selection}) SELECT {selection} FROM {old}")
    difference = db.execute(f"SELECT {selection} FROM {old} EXCEPT SELECT {selection} FROM {new} LIMIT 1")
    if difference.fetchone() is not None:
        raise AssessmentSchemaError("The copied assessment records differ from the originals.")
    db.execute(f"DROP TABLE {old}")
    db.execute(f"ALTER TABLE {new} RENAME TO {old}")
    for (sql,) in objects:
        db.execute(sql)


def repair_file_eval_schema_if_needed(conn: sqlite3.Connection, table_prefix: str) -> None:
    """Fix the former unprefixed FK without losing files, student links or grade receipts.

    Use the SQLite generalized ALTER TABLE procedure on the dedicated startup
    connection. Foreign key cascades must be disabled *before* BEGIN. No rows
    are rebound when their owning activities cannot be identified safely.
    """
    expected = table_prefix + "lti_activities"
    if not _wrong_targets(conn, expected):
        return
    if conn.in_transaction:
        raise AssessmentSchemaError("Assessment repair needs an idle startup connection.")
    foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    legacy = conn.execute("PRAGMA legacy_alter_table").fetchone()[0]
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        if conn.execute("PRAGMA foreign_keys").fetchone()[0]:
            raise AssessmentSchemaError("Could not isolate assessment table repair.")
        # A dependent view may reference the original name during the table swap.
        conn.execute("PRAGMA legacy_alter_table=ON")
        conn.execute("BEGIN IMMEDIATE")
        changed = _wrong_targets(conn, expected)
        if changed:
            _verify_parent(conn, expected)
            for table in changed:
                _rebuild(conn, table, expected)
            if _wrong_targets(conn, expected):
                raise AssessmentSchemaError("The repaired activity reference is incorrect.")
            for table in (_SUBMISSIONS, _STUDENTS, _GRADES):
                if _exists(conn, table) and conn.execute(f"PRAGMA foreign_key_check({table})").fetchone():
                    raise AssessmentSchemaError("Assessment references failed verification.")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute(f"PRAGMA legacy_alter_table={legacy}")
        conn.execute(f"PRAGMA foreign_keys={foreign_keys}")
    logger.info("Verified the assessment module activity references without discarding records.")


def ensure_mod_file_eval_student_name_column(conn: sqlite3.Connection) -> None:
    """Add student_name for LMS display name (CREATE IF NOT EXISTS does not add columns)."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='mod_file_eval_student_submissions'"
    ).fetchone()
    if not row:
        return
    cur = conn.execute("PRAGMA table_info(mod_file_eval_student_submissions)")
    cols = {r[1] for r in cur.fetchall()}
    if "student_name" not in cols:
        try:
            conn.execute("ALTER TABLE mod_file_eval_student_submissions ADD COLUMN student_name TEXT")
        except sqlite3.OperationalError:
            # Another worker can add the column between introspection and ALTER.
            current = conn.execute("PRAGMA table_info(mod_file_eval_student_submissions)")
            if not any(row[1] == "student_name" for row in current):
                raise
            return
        logger.info("Added mod_file_eval_student_submissions.student_name")


MIGRATION_SQL = [
    """CREATE TABLE IF NOT EXISTS mod_file_eval_launches (
        digest TEXT PRIMARY KEY,
        activity_id INTEGER NOT NULL REFERENCES {table_prefix}lti_activities(id) ON DELETE CASCADE,
        view_id TEXT NOT NULL,
        claims TEXT NOT NULL,
        expires_at INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_mod_fe_launch_expiry ON mod_file_eval_launches(expires_at)",

    # Old submission labels alone cannot prove which LMS user owns the work.
    # Preserve them unchanged and keep them out of automatic grade return.
    """
    CREATE TABLE IF NOT EXISTS mod_file_eval_learners (
        activity_id      INTEGER NOT NULL REFERENCES {table_prefix}lti_activities(id) ON DELETE CASCADE,
        installation     TEXT NOT NULL,
        lms_user_id      TEXT NOT NULL,
        student_id       TEXT NOT NULL UNIQUE,
        student_name     TEXT,
        protocol         TEXT NOT NULL CHECK (protocol IN ('1.1','1.3')),
        sourcedid        TEXT,
        PRIMARY KEY (activity_id, lms_user_id)
    )
    """,

    # ── File Submissions (one per individual or group upload) ──────────────
    """
    CREATE TABLE IF NOT EXISTS mod_file_eval_submissions (
        id              TEXT PRIMARY KEY,
        activity_id     INTEGER NOT NULL REFERENCES {table_prefix}lti_activities(id) ON DELETE CASCADE,
        file_name       TEXT NOT NULL,
        file_path       TEXT NOT NULL,
        file_size       INTEGER,
        file_type       TEXT,
        uploaded_by     TEXT NOT NULL,
        uploaded_at     INTEGER NOT NULL,
        group_code          TEXT,
        group_display_name  TEXT,
        max_group_members   INTEGER DEFAULT 1,
        student_note        TEXT,
        evaluation_status       TEXT,
        evaluation_started_at   INTEGER,
        evaluation_error        TEXT
    )
    """,

    "CREATE INDEX IF NOT EXISTS idx_mod_fe_sub_activity ON mod_file_eval_submissions(activity_id)",
    "CREATE INDEX IF NOT EXISTS idx_mod_fe_sub_eval_status ON mod_file_eval_submissions(evaluation_status)",
    "CREATE INDEX IF NOT EXISTS idx_mod_fe_sub_group_code ON mod_file_eval_submissions(group_code)",

    # The heartbeat covers the entire live batch, including files still in its queue.
    """
    CREATE TABLE IF NOT EXISTS mod_file_eval_attempts (
        file_submission_id TEXT PRIMARY KEY REFERENCES mod_file_eval_submissions(id) ON DELETE CASCADE,
        batch_id TEXT NOT NULL,
        heartbeat INTEGER NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_mod_fe_batch ON mod_file_eval_attempts(batch_id)",

    # ── Student Submissions (one per student – links student to a file submission) ─
    """
    CREATE TABLE IF NOT EXISTS mod_file_eval_student_submissions (
        id                      TEXT PRIMARY KEY,
        file_submission_id      TEXT NOT NULL REFERENCES mod_file_eval_submissions(id) ON DELETE CASCADE,
        student_id              TEXT NOT NULL,
        activity_id             INTEGER NOT NULL REFERENCES {table_prefix}lti_activities(id) ON DELETE CASCADE,
        lis_result_sourcedid    TEXT,
        joined_at               INTEGER NOT NULL,
        sent_to_moodle          INTEGER DEFAULT 0,
        sent_to_moodle_at       INTEGER,
        student_name            TEXT,
        UNIQUE(student_id, activity_id)
    )
    """,

    "CREATE INDEX IF NOT EXISTS idx_mod_fe_ssub_file ON mod_file_eval_student_submissions(file_submission_id)",
    "CREATE INDEX IF NOT EXISTS idx_mod_fe_ssub_student ON mod_file_eval_student_submissions(student_id)",
    "CREATE INDEX IF NOT EXISTS idx_mod_fe_ssub_activity ON mod_file_eval_student_submissions(activity_id)",

    # ── Grades (one per file submission – dual AI + professor model) ───────
    """
    CREATE TABLE IF NOT EXISTS mod_file_eval_grades (
        id                  TEXT PRIMARY KEY,
        file_submission_id  TEXT NOT NULL UNIQUE REFERENCES mod_file_eval_submissions(id) ON DELETE CASCADE,
        ai_score            REAL,
        ai_comment          TEXT,
        ai_evaluated_at     INTEGER,
        score               REAL,
        comment             TEXT,
        created_at          INTEGER NOT NULL,
        updated_at          INTEGER
    )
    """,

    "CREATE INDEX IF NOT EXISTS idx_mod_fe_grade_file ON mod_file_eval_grades(file_submission_id)",
    *publication.MIGRATIONS,
    # Preserve the last review separately from the fresh submission. Its old
    # file, group code and learner links cannot be used to deliver a grade.
    """CREATE TABLE IF NOT EXISTS mod_file_eval_previous_reviews (
        file_submission_id TEXT PRIMARY KEY REFERENCES mod_file_eval_submissions(id) ON DELETE CASCADE,
        reviewed_file_name TEXT NOT NULL,
        reviewed_at INTEGER,
        grade_json TEXT NOT NULL
    )""",
]
