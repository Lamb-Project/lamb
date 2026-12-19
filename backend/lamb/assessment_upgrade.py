"""Read-only assessment checks shared by the offline installer and startup repair."""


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


def _verify_parent(db, expected, *, repairing=True):
    if not _exists(db, expected):
        raise AssessmentSchemaError("The configured activity table is missing. Verify the database prefix.")
    for table in (_SUBMISSIONS, _STUDENTS):
        if not _exists(db, table) or not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            continue
        if repairing and _exists(db, "lti_activities"):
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


def preflight(db, prefix):
    """Check the verified copy. No migrations, repairs or writes occur here."""
    names = {row[0].lower() for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for suffix in ("creator_users", "lti_activities"):
        if (prefix + suffix).lower() not in names and any(n.endswith(suffix) for n in names):
            raise AssessmentSchemaError("The configured database prefix does not match the school.")
    expected = prefix + "lti_activities"
    repairing = bool(_wrong_targets(db, expected))
    # A correct declaration does not guarantee that earlier connections
    # enforced the foreign keys. Check the records in the copy as well.
    def populated(table):
        return table in names and db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None

    if repairing or populated(_SUBMISSIONS) or populated(_STUDENTS):
        _verify_parent(db, expected, repairing=repairing)
    for table in (_STUDENTS, _GRADES):
        if not populated(table):
            continue
        if _SUBMISSIONS not in names or db.execute(f"""
            SELECT 1 FROM {table} AS record
            LEFT JOIN {_SUBMISSIONS} AS upload ON upload.id = record.file_submission_id
            WHERE upload.id IS NULL LIMIT 1
        """).fetchone():
            raise AssessmentSchemaError("A student or grade lacks a matching file submission.")
