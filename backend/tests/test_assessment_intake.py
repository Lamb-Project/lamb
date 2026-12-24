"""Assessment deadlines and organization upload limits on original and replacement work."""
from contextlib import closing
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lamb import media_policy
from lamb.modules.file_evaluation import router, submission_policy as policy
from lamb.modules.file_evaluation.lti_passback import LTIGradePassback as Passback
from tests.test_file_evaluation_replacement import Store, activity, path


def settings(school, *, activity_id=1, **changes):
    with closing(school.connect()) as conn, conn:
        old, = conn.execute("SELECT setup_config FROM T_lti_activities WHERE id=?", (activity_id,)).fetchone()
        conn.execute("UPDATE T_lti_activities SET setup_config=? WHERE id=?",
                     (json.dumps({**json.loads(old), **changes}), activity_id))


def capacity(school, size):
    with closing(school.connect()) as conn, conn:
        conn.execute("UPDATE T_organizations SET config=? WHERE id=1",
                     (json.dumps({"site_upload_limit_bytes": size}),))


@pytest.fixture
def clock(monkeypatch):
    stamp = [1_800_000_000]
    monkeypatch.setattr(policy, "time", SimpleNamespace(time=lambda: stamp[0]))
    return stamp


def test_setup_utc_offset_and_teacher_edits_in_seconds_or_milliseconds_match(clock):
    for deadline in ("2027-01-15T08:00:00.000Z", "2027-01-15T09:00:00+01:00", 1800000000, 1800000000000):
        cfg = {"deadline": deadline}
        assert policy.deadline_seconds(deadline) == 1_800_000_000
        clock[0] = 1799999999.999
        assert not policy.state(cfg)["submissions_closed"]
        clock[0] = 1800000000
        assert policy.state(cfg)["submissions_closed"]
        assert not policy.state(cfg)["deadline_needs_review"]


def test_wall_time_uses_the_system_zone(monkeypatch):
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(policy.system_time, "local_zone", lambda: ZoneInfo("Europe/Madrid"))
    for month, utc_hour in (("01", "12"), ("07", "11")):
        wall = f"2027-{month}-15T13:00"
        assert policy.deadline_seconds(wall) == policy.deadline_seconds(f"2027-{month}-15T{utc_hour}:00Z")
    with pytest.raises(ValueError):
        policy.validate_deadline("2027-03-28T02:30")
    for value in ("2027-03-28T02:30", "2020-01-15", "invalid older value"):
        assert policy.state({"deadline": value}) == {"deadline_needs_review": True, "submissions_closed": False}
    for empty in (None, ""):
        assert policy.state({"deadline": empty}) == {"deadline_needs_review": False, "submissions_closed": False}
    for bad in (False, "bad", "2029-02-29", float("nan"), float("inf"), -1, 10**400, [], {}):
        with pytest.raises(ValueError):
            policy.validate_deadline(bad)


def test_close_reopen_and_group_join_use_the_current_teacher_setting(activity, clock):
    group = activity.submit(course=2)["file_submission"]
    code = group["group_code"]
    settings(activity, activity_id=2, deadline=clock[0])
    with pytest.raises(policy.SubmissionClosed):
        activity.submit(course=2, who="other")
    with pytest.raises(policy.SubmissionClosed):
        activity.svc.join_group(2, code, "new")
    with pytest.raises(policy.SubmissionClosed):
        activity.submit(course=2, data=b"new contents")
    assert activity.svc.get_student_submission(2, "owner")["file_submission"]["id"] == group["id"]
    settings(activity, activity_id=2, deadline=clock[0]+60)
    activity.svc.join_group(2, code, "new")
    clock[0] += 65
    with pytest.raises(policy.SubmissionClosed):
        activity.submit(course=2)
    settings(activity, activity_id=2, deadline=None)
    assert activity.submit(course=2)["file_submission"]["id"] != group["id"]


@pytest.mark.parametrize("reason", ["deadline", "size", "inactive"])
def test_rules_changing_during_replacement_preserve_published_work(activity, clock, monkeypatch, reason):
    original = activity.submit()
    activity.grade.create_or_update_grade(original["file_submission"]["id"], 7, "Reviewed")
    assert Passback.send_activity_grades(1)["sent"] == 1
    original_files = sorted(activity.root.rglob("*.pdf"))
    save = Store.save_submission_file

    def during_upload(**kwargs):
        staged = save(**kwargs)
        if reason == "deadline":
            settings(activity, deadline=clock[0]-1)
        elif reason == "inactive":
            with closing(activity.connect()) as conn, conn:
                conn.execute("UPDATE T_lti_activities SET status='inactive' WHERE id=1")
        else:
            capacity(activity, 5)
        return staged

    monkeypatch.setattr(Store, "save_submission_file", staticmethod(during_upload))
    expected = {"deadline": policy.SubmissionClosed, "inactive": ValueError, "size": policy.SubmissionTooLarge}
    with pytest.raises(expected[reason]) as rejected:
        activity.submit(data=b"correction")
    if reason == "inactive":
        assert "Activity not found" in str(rejected.value)
    assert sorted(activity.root.rglob("*.pdf")) == original_files
    assert path(original).read_bytes() == b"%PDF-1.6 first"
    current = activity.svc.get_student_submission(1, "owner")
    assert current["grade"]["score"] == 7 and current["student_submission"]["sent_to_moodle"]


def test_only_the_current_upload_can_be_replayed(activity):
    from lamb.creation_request import CreationRequest
    from lamb.migrations import MigrationRunner
    with closing(activity.connect()) as conn, conn:
        MigrationRunner(activity.svc.db)._migration_60(conn.cursor())
    initial = activity.submit()["file_submission"]["id"]
    request = CreationRequest("learner", "assessment.upload.1", "attempt", "fingerprint")

    def send():
        return activity.svc.create_submission(1, "owner", "new.pdf", b"%PDF-1.6 new", "application/pdf",
                                              creation=request, previous=initial)["file_submission"]["id"]

    saved = send()
    assert send() == saved
    assert activity.svc.get_student_submission(1, "owner", receipt=request)["file_submission"]["id"] == saved
    updated = activity.submit(data=b"third")["file_submission"]["id"]
    with pytest.raises(ValueError, match="replaced"):
        send()
    assert activity.svc.get_student_submission(1, "owner", receipt=request) is None
    assert activity.svc.get_student_submission(1, "owner")["file_submission"]["id"] == updated


def test_site_and_school_file_allowances_apply_even_with_chat_attachments_off(activity):
    assert activity.svc.submission_limit(1) == media_policy.DEFAULT_UPLOAD_LIMIT
    capacity(activity, 120)
    assert activity.svc.submission_limit(1) == 120
    with closing(activity.connect()) as conn, conn:
        conn.execute("INSERT INTO T_organizations VALUES(2, 'faculty', ?)",
                     (json.dumps({"upload_limit_bytes": 17, "features": {"student_uploads": False}}),))
        conn.execute("UPDATE T_lti_activities SET organization_id=2 WHERE id=1")
    assert activity.svc.submission_limit(1) == 17
    assert activity.svc.submission_limit(2) == 120
    assert len(path(activity.submit(data=b"12345678")).read_bytes()) == 17
    with pytest.raises(policy.SubmissionTooLarge):
        activity.submit(data=b"123456789")


@pytest.mark.parametrize("replacement", [False, True])
def test_deadline_and_receipt_use_server_start_before_reading_pdf(activity, clock, monkeypatch, replacement):
    if replacement:
        activity.submit()
    start = clock[0]
    settings(activity, deadline=start + 5)
    app = FastAPI()
    app.include_router(router.router)
    monkeypatch.setattr(router, "_service", activity.svc)
    monkeypatch.setattr(router, "_decode_jwt", lambda request: {})
    monkeypatch.setattr(router, "_assert_activity", lambda payload, aid: None)
    monkeypatch.setattr(router, "_require_learner", lambda payload: "owner")
    read_pdf = router._read_pdf

    async def slow_pdf(*args):
        clock[0] += 15
        return await read_pdf(*args)

    monkeypatch.setattr(router, "_read_pdf", slow_pdf)
    with TestClient(app) as client:
        def upload():
            # The only time that counts comes from the server.
            return client.post("/activities/1/submissions?started_at=1",
                               files={"file": ("draft.pdf", b"%PDF-1.6 slow")})
        response = upload()
        assert response.status_code == 200, response.text
        latest = activity.svc.get_student_submission(1, "owner")["file_submission"]
        assert latest["uploaded_at"] == start
        assert clock[0] == start + 15
        assert upload().status_code == 409
        assert clock[0] == start + 15
        assert activity.svc.get_student_submission(1, "owner")["file_submission"]["id"] == latest["id"]


def test_browser_upload_limits_and_deadline_have_distinct_feedback(activity, clock, monkeypatch):
    app = FastAPI()
    app.include_router(router.router)
    monkeypatch.setattr(router, "_service", activity.svc)
    monkeypatch.setattr(router, "_decode_jwt", lambda request: {})
    monkeypatch.setattr(router, "_assert_activity", lambda payload, aid: None)
    monkeypatch.setattr(router, "_require_learner", lambda payload: "owner")
    capacity(activity, 17)
    with TestClient(app) as client:
        def send(extra):
            return client.post("/activities/1/submissions", files={"file": ("draft.pdf", b"%PDF-1.6 "+extra)},
                               data={"student_note": "Test"})
        assert send(b"12345678").status_code == 200
        for extra in (b"123456789", b"x"*20000):
            reply = send(extra)
            assert reply.status_code == 413 and reply.json()["detail"]["code"] == "pdf_too_large"
        settings(activity, deadline=clock[0])
        reply = send(b"x")
        assert reply.status_code == 409 and reply.json()["detail"]["code"] == "assessment_closed"
        reply = client.post("/submissions/join?activity_id=1", json={"group_code": "ABCDEFGH"})
        assert reply.status_code == 409 and reply.json()["detail"]["code"] == "assessment_closed"
