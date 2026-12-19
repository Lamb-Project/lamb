"""Grade delivery must leave the shared SQLite writer available between results."""
import sqlite3
from types import SimpleNamespace

import pytest

from lamb import database_manager, lti_activity_manager
from lamb.lti13 import grades
from lamb.modules.file_evaluation.lti_passback import LTIGradePassback


@pytest.fixture(params=["lti11", "lti13"])
def delivery(tmp_path, monkeypatch, request):
    path = tmp_path / "grades.db"

    def connect():
        return sqlite3.connect(path, timeout=0.1)

    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
            CREATE TABLE T_lti_activities (
                id INTEGER PRIMARY KEY, resource_link_id TEXT,
                lis_outcome_service_url TEXT);
            CREATE TABLE unrelated_settings (id INTEGER PRIMARY KEY, value INTEGER);
            INSERT INTO unrelated_settings VALUES (1, 0);
        """)
        from lamb.modules.file_evaluation.migrations import MIGRATION_SQL
        for statement in MIGRATION_SQL:
            conn.execute(statement.format(table_prefix="T_"))
        from lamb.lti13.store import migrate as migrate_lti13
        migrate_lti13(conn.cursor(), "T_")
        # The activity is the same one on both versions; what differs is each learner's latest launch (#579).
        resource = "activity"
        conn.execute("INSERT INTO T_lti_activities VALUES (1, ?, ?)",
                     (resource, "https://moodle.example.test/outcomes"))
        for n in range(3):
            conn.execute("""INSERT INTO mod_file_eval_learners
                (activity_id,installation,lms_user_id,student_id,protocol,sourcedid) VALUES (1,'',?,?,?,?)""",
                (f"subject-{n}", f"student-{n}", "1.3" if request.param == "lti13" else "1.1", f"target-{n}"))
            conn.execute("""INSERT INTO mod_file_eval_submissions
                (id, activity_id, file_name, file_path, uploaded_by, uploaded_at)
                VALUES (?, 1, 'sample.pdf', 'sample.pdf', ?, 10)""", (f"file-{n}", f"student-{n}"))
            conn.execute("""INSERT INTO mod_file_eval_student_submissions
                (id, file_submission_id, activity_id, student_id, lis_result_sourcedid, joined_at)
                VALUES (?, ?, 1, ?, ?, 11)""",
                (f"submission-{n}", f"file-{n}", f"student-{n}", f"target-{n}"))
            conn.execute("""INSERT INTO mod_file_eval_grades
                (id, file_submission_id, score, comment, created_at)
                VALUES (?, ?, 8, 'Reviewed', 12)""", (f"grade-{n}", f"file-{n}"))
            if request.param == "lti13":
                conn.execute("INSERT INTO T_lti13_grade_endpoints VALUES (?,?,1,'d',?,'{}',1)",
                             ("activity", f"student-{n}", f"subject-{n}"))
        conn.commit()
    finally:
        conn.close()

    db = SimpleNamespace(table_prefix="T_", get_connection=connect)
    monkeypatch.setattr(database_manager, "LambDatabaseManager", lambda: db)
    monkeypatch.setattr(lti_activity_manager, "LtiActivityManager",
                        lambda: SimpleNamespace(get_lti_credentials=lambda: ("key", "secret")))

    def transport(callback):
        if request.param == "lti13":
            monkeypatch.setattr(grades, "send_score",
                                lambda resource, student, score, comment, **kw: callback(student))
        else:
            monkeypatch.setattr(LTIGradePassback, "send_grade_to_moodle",
                                lambda **kw: callback(kw["lis_result_sourcedid"].replace("target-", "student-")))

    def flags():
        c = connect()
        try:
            return dict(c.execute("SELECT student_id, sent_to_moodle FROM mod_file_eval_student_submissions"))
        finally:
            c.close()

    return SimpleNamespace(connect=connect, transport=transport, flags=flags)


def test_unrelated_writes_and_completed_results_are_available_during_delivery(delivery):
    completed = []

    def send(student):
        # A separate connection writes another table while the LMS request is active.
        other = delivery.connect()
        try:
            with other:
                other.execute("UPDATE unrelated_settings SET value = value + 1 WHERE id = 1")
            saved = delivery.flags()
            assert all(saved[previous] == 1 for previous in completed)
        finally:
            other.close()
        completed.append(student)
        return {"success": True, "status_code": 200}

    delivery.transport(send)
    result = LTIGradePassback.send_activity_grades(1)
    assert result["success"] is True
    assert result["sent"] == 3 and result["failed"] == 0
    assert all(delivery.flags().values())


def test_partial_delivery_keeps_successes_and_reports_the_failed_student(delivery):
    attempted = []

    def send(student):
        attempted.append(student)
        if len(attempted) == 2:
            return {"success": False, "status_code": 503, "error_message": "LMS unavailable"}
        return {"success": True, "status_code": 200}

    delivery.transport(send)
    result = LTIGradePassback.send_activity_grades(1)
    assert result["success"] is False
    assert result["sent"] == 2 and result["failed"] == 1
    assert result["error"] == f"{attempted[1]}: LMS unavailable"
    assert delivery.flags() == {student: int(i != 1) for i, student in enumerate(attempted)}
    assert [r["success"] for r in result["results"]] == [True, False, True]


def test_later_interruption_does_not_lose_a_successful_delivery_record(delivery):
    attempted = []

    def send(student):
        attempted.append(student)
        if len(attempted) == 2:
            raise RuntimeError("Delivery interrupted")
        return {"success": True, "status_code": 200}

    delivery.transport(send)
    with pytest.raises(RuntimeError, match="Delivery interrupted"):
        LTIGradePassback.send_activity_grades(1)
    saved = delivery.flags()
    assert saved[attempted[0]] == 1
    assert sum(saved.values()) == 1


def test_failed_status_write_releases_the_lock_and_keeps_earlier_results(delivery):
    attempted = []

    def send(student):
        attempted.append(student)
        if len(attempted) == 2:
            other = delivery.connect()
            try:
                other.execute("""CREATE TRIGGER reject_status BEFORE UPDATE
                    ON mod_file_eval_student_submissions
                    BEGIN SELECT RAISE(ABORT, 'Cannot save status'); END""")
            finally:
                other.close()
        return {"success": True, "status_code": 200}

    delivery.transport(send)
    with pytest.raises(sqlite3.IntegrityError, match="Cannot save status"):
        LTIGradePassback.send_activity_grades(1)
    assert delivery.flags()[attempted[0]] == 1
    other = delivery.connect()
    try:
        with other:
            other.execute("UPDATE unrelated_settings SET value = 99")
    finally:
        other.close()


def test_a_submission_handed_in_on_lti13_gets_its_basic_outcomes_target_from_a_later_lti11_launch(delivery, request):
    """An LMS changes the tool from LTI 1.3 to LTI 1.1 (#579): the learner's submission has no
    Basic Outcomes identifier until the learner opens the activity again."""
    if request.node.callspec.params["delivery"] != "lti11":
        pytest.skip("the case is the LTI 1.1 side")
    from lamb.modules.file_evaluation.service import FileEvalService
    conn = delivery.connect()
    try:
        with conn:
            conn.execute("UPDATE mod_file_eval_student_submissions SET lis_result_sourcedid=NULL")
            conn.execute("UPDATE mod_file_eval_learners SET sourcedid=NULL")
    finally:
        conn.close()
    sent = []
    delivery.transport(lambda student: sent.append(student) or {"success": True, "status_code": 200})
    assert LTIGradePassback.send_activity_grades(1)["error"] == "No graded submissions with a grade-return target"
    service = FileEvalService.__new__(FileEvalService)
    service.db = SimpleNamespace(table_prefix="T_", get_connection=delivery.connect)
    from lamb.modules.file_evaluation import learners
    for subject, target in (("subject-1", "target-1"), ("subject-2", "  ")):
        launch = SimpleNamespace(is_instructor=False, lms_user_id=subject, lms_instance="", display_name="",
                                 resource_link_id="activity", lti_version="1.1", lis_result_sourcedid=target)
        learners.record_launch(service.db, {"id": 1}, launch)
    result = LTIGradePassback.send_activity_grades(1)
    assert result["sent"] == 1 and sent == ["student-1"]
    assert not result["success"] and result["failed"] == 2
    assert result["error_code"] == "student_must_reopen"


def test_a_failed_delivery_carries_a_code_the_page_can_translate(delivery):
    """#586: the teacher's page says what to do in its language; the message stays as the detail."""
    attempted = []

    def send(student):
        attempted.append(student)
        if len(attempted) == 2:
            return {"success": False, "status_code": None, "error_message": "Connection error: unreachable"}
        return {"success": True, "status_code": 200}

    delivery.transport(send)
    result = LTIGradePassback.send_activity_grades(1)
    assert result["success"] is False and result["error_code"] == "lms_unreachable"
    assert [r["error_code"] for r in result["results"]] == [None, "lms_unreachable", None]


def test_an_activity_the_lms_gave_no_grade_address_for_says_so_with_a_code(delivery, request):
    if request.node.callspec.params["delivery"] != "lti11":
        pytest.skip("Basic Outcomes only")
    conn = delivery.connect()
    try:
        with conn:
            conn.execute("UPDATE T_lti_activities SET lis_outcome_service_url=NULL")
    finally:
        conn.close()
    result = LTIGradePassback.send_activity_grades(1)
    assert result["error"] == "No lis_outcome_service_url on activity" and result["error_code"] == "no_grade_service"


def student_view(delivery, number=0):
    from lamb.modules.file_evaluation.service import FileEvalService
    service = FileEvalService.__new__(FileEvalService)
    service.db = SimpleNamespace(table_prefix="T_", get_connection=delivery.connect)
    return service.get_student_submission(1, f"student-{number}")


def test_later_draft_and_failed_sync_never_replace_the_last_success(delivery):
    assert student_view(delivery)["grade"] is None
    delivery.transport(lambda _: {"success": True})
    assert LTIGradePassback.send_activity_grades(1)["sent"] == 3
    public = student_view(delivery)
    assert public["grade"]["comment"] == "Reviewed"
    with delivery.connect() as changes:
        changes.execute("""UPDATE mod_file_eval_grades SET ai_score=2, ai_comment='New suggestion',
                        score=0, comment='Private correction' WHERE file_submission_id='file-0'""")
    assert delivery.flags()["student-0"] == 0
    assert student_view(delivery) == public
    delivery.transport(lambda student: {"success": student != "student-0", "error_message": "Unavailable"})
    assert LTIGradePassback.send_activity_grades(1)["failed"] == 1
    assert student_view(delivery) == public
    delivery.transport(lambda _: {"success": True})
    assert LTIGradePassback.send_activity_grades(1)["sent"] == 3
    after = student_view(delivery)
    assert after["grade"]["score"] == 0
    assert after["grade"]["comment"] == "Private correction"
    assert after["grade"]["ai_score"] == 2 and after["student_submission"]["sent_to_moodle"] == 1
    with delivery.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM mod_file_eval_releases").fetchone()[0] == 3


def test_ai_recalculation_cannot_change_a_published_view(delivery):
    delivery.transport(lambda _: {"success": True})
    LTIGradePassback.send_activity_grades(1)
    original = student_view(delivery)
    with delivery.connect() as changes:
        changes.execute("UPDATE mod_file_eval_grades SET ai_score=1, ai_comment='Unreviewed suggestion'")
    assert student_view(delivery) == original


def test_one_missing_destination_does_not_count_as_success(delivery):
    with delivery.connect() as conn:
        conn.execute("DELETE FROM T_lti13_grade_endpoints WHERE student_email='student-1'")
        conn.execute("UPDATE mod_file_eval_student_submissions SET lis_result_sourcedid=NULL WHERE student_id='student-1'")
    sent = []
    delivery.transport(lambda student: sent.append(student) or {"success": True})
    result = LTIGradePassback.send_activity_grades(1)
    assert not result["success"] and result["sent"] == 2 and result["failed"] == 1
    assert sorted(sent) == ["student-0", "student-2"]
    assert result["error_code"] == "student_must_reopen"
    assert student_view(delivery, 1)["grade"] is None


def test_group_members_keep_distinct_last_successes(delivery):
    with delivery.connect() as conn:
        conn.execute("UPDATE mod_file_eval_student_submissions SET file_submission_id='file-0'")
    delivery.transport(lambda _: {"success": True})
    LTIGradePassback.send_activity_grades(1)
    with delivery.connect() as conn:
        conn.execute("UPDATE mod_file_eval_grades SET score=9, comment='Second review' WHERE file_submission_id='file-0'")
    delivery.transport(lambda student: {"success": student != "student-2"})
    result = LTIGradePassback.send_activity_grades(1)
    assert result["sent"] == 2 and result["failed"] == 1
    assert [student_view(delivery, i)["grade"]["score"] for i in range(3)] == [9, 9, 8]
    assert student_view(delivery, 2)["grade"]["comment"] == "Reviewed"


def test_an_edit_during_delivery_never_releases_the_new_score(delivery):
    called = []

    def modify(student):
        called.append(student)
        with delivery.connect() as conn:
            conn.execute("UPDATE mod_file_eval_grades SET score=1, comment='Different edit'")
        return {"success": True, "status_code": 200}

    delivery.transport(modify)
    result = LTIGradePassback.send_activity_grades(1)
    assert len(called) == 1
    assert not result["success"] and result["error_code"] == "stale_grade"
    assert result["failed"] == 3
    for i in range(3):
        grade = student_view(delivery, i)["grade"]
        if called[0] == f"student-{i}":
            assert grade["score"] == 8 and grade["comment"] == "Reviewed"
        else:
            assert grade is None
    assert not any(delivery.flags().values())


def test_legacy_release_upgrade_is_idempotent_and_excludes_later_changes(delivery):
    from lamb.modules.file_evaluation.publication import MIGRATIONS
    with delivery.connect() as conn:
        conn.execute("UPDATE mod_file_eval_student_submissions SET sent_to_moodle=1,sent_to_moodle_at=15")
        conn.execute("UPDATE mod_file_eval_grades SET updated_at=16 WHERE file_submission_id='file-1'")
        conn.execute("UPDATE mod_file_eval_submissions SET uploaded_at=16 WHERE id='file-2'")
        for _ in range(2):
            for sql in MIGRATIONS:
                conn.execute(sql)
    assert student_view(delivery, 0)["grade"]["score"] == 8
    for i in (1, 2):
        restored = student_view(delivery, i)
        assert not restored["student_submission"]["sent_to_moodle"] and restored["grade"] is None
    with delivery.connect() as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("DELETE FROM T_lti_activities WHERE id=1")
        assert conn.execute("SELECT COUNT(*) FROM mod_file_eval_releases").fetchone()[0] == 0


def test_another_learner_relaunches_while_the_instructor_is_sending_a_batch(delivery):
    sent = []

    def send(student):
        sent.append(student)
        if len(sent) == 1:
            # One student switches LTI version before the teacher reaches their row.
            with delivery.connect() as conn:
                other, = conn.execute("""SELECT student_id FROM mod_file_eval_learners
                                         WHERE student_id != ? ORDER BY student_id LIMIT 1""", (student,)).fetchone()
                conn.execute("""UPDATE mod_file_eval_learners SET protocol=CASE protocol
                                  WHEN '1.1' THEN '1.3' ELSE '1.1' END WHERE student_id=?""", (other,))
        return {"success": True, "status_code": 200}

    delivery.transport(send)
    result = LTIGradePassback.send_activity_grades(1)
    assert result["sent"] == len(sent) == 2 and result["failed"] == 1
    assert result["error_code"] == "stale_grade"
    assert sum(delivery.flags().values()) == 2


def test_the_lms_grade_destination_changes_during_the_batch(delivery):
    sent = []

    def send(student):
        sent.append(student)
        if len(sent) == 1:
            with delivery.connect() as conn:
                # The LMS replaces the grade column or the Basic Outcomes service.
                conn.execute("UPDATE T_lti13_grade_endpoints SET endpoint=?", ('{"lineitem":"new"}',))
                conn.execute("UPDATE T_lti_activities SET lis_outcome_service_url='https://moodle.example.test/new'")
        return {"success": True, "status_code": 200}

    delivery.transport(send)
    result = LTIGradePassback.send_activity_grades(1)
    assert len(sent) == 1
    assert result["sent"] == 0 and result["failed"] == 3 and result["error_code"] == "stale_grade"
    assert sum(delivery.flags().values()) == 0
