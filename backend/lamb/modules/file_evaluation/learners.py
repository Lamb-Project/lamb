"""Bind assessment work and grade destinations to a verified LMS participant.

An activity is bound to one installation by activity_access.record_launch. The
subject is stable across Moodle logins and protocol changes. The generated key
is local to one activity and uses a different domain from old login labels.
"""
from contextlib import closing
from uuid import uuid4

from fastapi import HTTPException

from lamb import activity_access
from lamb.lti13.store import Store, installation_of
from lamb.lti_access import same_instance


def record_launch(db, activity, ctx):
    """Run after launch, organization and course checks, before issuing a learner session."""
    if ctx.is_instructor or not ctx.lms_user_id or not ctx.lms_user_id.strip():
        raise HTTPException(400, "A learner identifier is required for assessment.")
    origin = installation_of(ctx.lms_instance, db)
    recorded = activity_access.scope_instance(db, activity.get("lms_scope"))
    if recorded and not same_instance(recorded, origin):
        raise HTTPException(403, "This assessment belongs to another LMS installation.")
    name = (ctx.display_name or "").strip()
    if name in ("", "LMS user", "LTI User", ctx.lms_user_id):
        name = None
    ags = ctx.lti_version == "1.3.0"
    protocol = "1.3" if ags else "1.1"
    target = None if ags else (ctx.lis_result_sourcedid or "").strip() or None
    aid = activity["id"]
    store = Store(db)
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT student_id, installation, protocol, sourcedid
                 FROM mod_file_eval_learners WHERE activity_id=? AND lms_user_id=?""",
            (aid, ctx.lms_user_id),
        ).fetchone()
        if row:
            student, previous, last_protocol, last_target = row
            if not same_instance(previous, origin):
                raise HTTPException(403, "This learner belongs to another LMS installation.")
            if not ags and last_protocol == "1.1":
                target = target or last_target
            conn.execute(
                """UPDATE mod_file_eval_learners SET student_name=?, protocol=?, sourcedid=?
                     WHERE student_id=?""", (name, protocol, target, student),
            )
        else:
            student = uuid4().hex + "@assessment.invalid"
            conn.execute(
                """INSERT INTO mod_file_eval_learners
                   (activity_id, installation, lms_user_id, student_id, student_name, protocol, sourcedid)
                   VALUES (?,?,?,?,?,?,?)""",
                (aid, origin, ctx.lms_user_id, student, name, protocol, target),
            )
        if ags:
            store.save_grade_endpoint(ctx.resource_link_id, student, ctx.registration_id, ctx.deployment_id,
                                      ctx.lms_user_id, ctx.grade_endpoint or {}, connection=conn)
        else:
            store.clear_grade_endpoint(ctx.resource_link_id, student, connection=conn)
        conn.execute(
            """UPDATE mod_file_eval_student_submissions
                  SET lis_result_sourcedid=?, student_name=?
                WHERE activity_id=? AND student_id=?""", (target, name, aid, student),
        )
    return student


def require_session(db, payload):
    """An earlier session with a login-derived address must be reopened through the LMS."""
    student = payload.get("lti_user_email", "")
    with closing(db.get_connection()) as conn:
        row = conn.execute(
            """SELECT installation FROM mod_file_eval_learners
                WHERE activity_id=? AND student_id=? AND lms_user_id=?""",
            (payload.get("lti_activity_id"), student, payload.get("lti_lms_user_id")),
        ).fetchone()
    if not row or not same_instance(row[0], installation_of(payload.get("lti_lms_instance"), db)):
        raise HTTPException(401, "Please reopen the assessment from the LMS.")


def current_details(conn, activity_id, student_id, sourcedid, student_name):
    """A stale browser tab must never overwrite a later launch's name or destination."""
    row = conn.execute(
        """SELECT sourcedid, student_name FROM mod_file_eval_learners
             WHERE activity_id=? AND student_id=?""", (activity_id, student_id),
    ).fetchone()
    if row:
        return row["sourcedid"], row["student_name"]
    # Existing unbound records remain readable by instructors. Never auto-link them by a label.
    return sourcedid, student_name
