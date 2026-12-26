"""Exercise supervised assessment through the two launch protocols and the instructor's batch."""
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import config
from lamb import lti_activity_manager, lti_router
from lamb.lti13 import grades, network
from lamb.lti_activity_manager import LtiActivityManager
from lamb.modules.file_evaluation import FileEvalModule, grade_service, migrations, router, service
from lamb.modules.file_evaluation.lti_passback import LTIGradePassback
from tests.test_lti_one_installation import SCHOOL, OTHER, lms


@pytest.fixture
def assessment(lms, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "LAMB_DB_PATH", str(tmp_path))
    db = lms.db
    with db.get_connection() as conn:
        for sql in migrations.MIGRATION_SQL:
            conn.execute(sql.format(table_prefix="T_"))
    activity = lms.activity("57", json.dumps(["1.1", SCHOOL]))
    db.update_lti_activity(activity, activity_type="file_evaluation")
    module = FileEvalModule.__new__(FileEvalModule)
    module.db_manager = db
    for component in (service, grade_service, lti_activity_manager):
        monkeypatch.setattr(component, "LambDatabaseManager", lambda: db)
    module.service = service.FileEvalService()
    monkeypatch.setattr(lti_router, "get_module", lambda name: module)

    # Real grade construction, with the two outbound transports captured locally.
    deliveries = []
    monkeypatch.setattr(LtiActivityManager, "get_lti_credentials", lambda self: ("key", "secret"))
    monkeypatch.setattr(grades, "access_token", lambda *args: "test")
    original = network.request

    def request(method, url, **kwargs):
        if method != "POST":
            return original(method, url, **kwargs)
        payload = kwargs["payload"]
        deliveries.append(("1.3", payload["userId"], payload["scoreGiven"]))
        return {}

    def outcomes(**kwargs):
        deliveries.append(("1.1", kwargs["lis_result_sourcedid"], kwargs["score"]))
        return {"success": True}

    monkeypatch.setattr(network, "request", request)
    monkeypatch.setattr(LTIGradePassback, "send_grade_to_moodle", outcomes)

    monkeypatch.setattr(router, "_service", module.service)
    monkeypatch.setattr(router, "_grade_svc", module.service.grade_svc)
    lms.client.app.include_router(router.router)
    sessions = {}

    def redeem(reply):
        page = urlsplit(reply.headers["location"])
        query = parse_qs(page.query)
        assert set(query) == {"activity_id", "view", "lang"}
        assert reply.headers["cache-control"] == "no-store"
        data = {"ticket": parse_qs(page.fragment)["launch"][0], "view": query["view"][0]}
        url = f"/activities/{query['activity_id'][0]}/session"
        issued = lms.client.post(url, data=data)
        assert issued.status_code == 200, issued.text[:95]
        assert issued.headers["cache-control"] == "no-store"
        assert lms.client.post(url, data=data).status_code == 401
        return issued.json()["token"]

    def instructor():
        reply = lms.on11("57", user="teacher", login="teacher", teacher=True)
        assert reply.status_code == 303
        token = redeem(reply)
        return {"Authorization": "Bearer " + token}

    def launch(version, subject, login, target="", resource="57"):
        if version == "1.1":
            reply = lms.on11(resource, user=subject, login=login, sourcedid=target)
        else:
            reply = lms.on13(resource, user=subject, login=login)
        assert reply.status_code == 303, reply.text[:200]
        token = redeem(reply)
        payload = lti_router.lamb_auth.decode_token(token)
        assert payload["lti_lms_user_id"] == subject and not payload["is_instructor"]
        assert "lis_result_sourcedid" not in payload
        sessions[key(payload)] = {"Authorization": "Bearer " + token}
        return payload

    def upload(learner, filename="first.pdf"):
        return module.service.create_submission(
            learner["lti_activity_id"], learner["lti_user_email"], filename,
            b"%PDF-1.6 test", "application/pdf", learner.get("lis_result_sourcedid"),
            student_name=learner["lti_display_name"])

    def mark(view, score):
        module.service.grade_svc.create_or_update_grade(view["file_submission"]["id"], score)

    def batch():
        return LTIGradePassback.send_activity_grades(activity)

    return SimpleNamespace(launch=launch, activity=activity, upload=upload, mark=mark, batch=batch,
                           lms=lms, service=module.service, sent=deliveries, client=lms.client,
                           instructor=instructor, headers=lambda learner: sessions[key(learner)])


def key(learner):
    return learner["lti_user_email"]


@pytest.mark.parametrize("version", ["1.1", "1.3"])
def test_distinct_learners_stay_separate_at_launch_and_in_the_batch(assessment, version):
    a = assessment
    first = a.launch(version, "42", "ana sofia", "dest42")
    first_file = a.upload(first)
    a.mark(first_file, 7)
    second = a.launch(version, "43", "ana@sofia", "dest43")
    assert a.sent == [] and key(first) != key(second)
    assert a.service.get_student_submission(a.activity, key(second)) is None
    a.mark(a.upload(second), 9)
    again = a.launch(version, "42", "", "renewed42")
    assert key(again) == key(first)
    assert a.service.get_student_submission(a.activity, key(again))["file_submission"]["id"] == first_file["file_submission"]["id"]
    assert a.sent == [] and a.batch()["sent"] == 2
    assert sorted(a.sent) == ([(version, "dest43", 9), (version, "renewed42", 7)] if version == "1.1"
                             else [(version, "42", 7), (version, "43", 9)])


def test_one_learner_keeps_a_group_across_protocol_changes_and_replacement(assessment):
    a = assessment
    a.lms.db.update_lti_activity(a.activity, setup_config='{"submission_type":"group","max_group_size":3}')
    first = a.launch("1.1", "42", "ada", "old-target")
    original = a.upload(first)
    second = a.launch("1.3", "43", "bruno")
    a.service.join_group(a.activity, original["file_submission"]["group_code"], key(second))
    new_first = a.launch("1.3", "42", "ada-new")
    new_second = a.launch("1.1", "43", "", "new-target")
    assert key(first) == key(new_first) and key(second) == key(new_second)
    changed = a.upload(new_first, "replacement.pdf")
    current = a.service.get_student_submission(a.activity, key(new_second))
    assert current["file_submission"]["id"] == changed["file_submission"]["id"]
    assert changed["file_submission"]["id"] != original["file_submission"]["id"]
    a.mark(changed, 8)
    assert a.sent == [] and a.batch()["sent"] == 2
    assert sorted(a.sent) == [("1.1", "new-target", 8), ("1.3", "42", 8)]


def test_relaunch_refreshes_the_destination_even_if_an_earlier_tab_uploads(assessment):
    a = assessment
    original = a.launch("1.1", "42", "learner", "first")
    a.launch("1.1", "42", "learner", "current")
    a.mark(a.upload(original), 6)
    assert a.batch()["sent"] == 1
    assert a.sent == [("1.1", "current", 6)]


def test_legacy_label_is_preserved_and_excluded_from_the_grade_batch(assessment):
    a = assessment
    legacy = lti_router.manager.generate_student_email("ada", "57")
    earlier = a.service.create_submission(a.activity, legacy, "legacy.pdf", b"%PDF-1.6 old",
                                          "application/pdf", "unverified")
    a.mark(earlier, 5)
    ada = a.launch("1.1", "42", "ada", "current")
    assert key(ada) != legacy and a.service.get_student_submission(a.activity, key(ada)) is None
    with a.lms.db.get_connection() as conn:
        assert conn.execute("SELECT lis_result_sourcedid FROM mod_file_eval_student_submissions WHERE student_id=?",
                            (legacy,)).fetchone()[0] == "unverified"
    a.mark(a.upload(ada), 9)
    result = a.batch()
    assert a.sent == [("1.1", "current", 9)]
    assert result["sent"] == result["failed"] == 1 and not result["success"]
    assert result["error_code"] == "identity_review"


def test_activity_and_site_must_match_before_a_target_or_history_changes(assessment):
    a = assessment
    first = a.launch("1.3", "42", "ada")
    a.mark(a.upload(first), 8)
    other_activity = a.lms.activity("58", json.dumps(["1.1", SCHOOL]))
    a.lms.db.update_lti_activity(other_activity, activity_type="file_evaluation")
    new = a.launch("1.1", "42", "ada", "second-course", resource="58")
    assert key(first) != key(new)
    assert a.service.get_student_submission(other_activity, key(new)) is None
    # Another school's activity 57 is a different one, still waiting to be set up.
    elsewhere = a.lms.on11("57", user="42", login="ada", guid=OTHER, sourcedid="other-school")
    assert elsewhere.status_code == 200 and "location" not in elsewhere.headers
    a.instructor()
    assert a.batch()["sent"] == 1 and a.sent == [("1.3", "42", 8)]


def test_a_mismatched_grade_service_recipient_stops_that_grade_only(assessment):
    a = assessment
    first = a.launch("1.3", "42", "ada")
    a.mark(a.upload(first), 8)
    a.mark(a.upload(a.launch("1.1", "43", "bea", "dest43")), 7)
    with a.lms.db.get_connection() as conn:
        conn.execute("UPDATE T_lti13_grade_endpoints SET subject='unknown' WHERE student_email=?", (key(first),))
    batch = a.batch()
    assert batch["error_code"] == "identity_review" and batch["sent"] == batch["failed"] == 1
    assert a.sent == [("1.1", "dest43", 7)]


def test_group_roster_is_for_members_and_their_teacher(assessment):
    a = assessment
    a.lms.db.update_lti_activity(a.activity, setup_config='{"submission_type":"group","max_group_size":3}')
    first = a.launch("1.1", "42", "ada", "grade-receiver-42")
    second = a.launch("1.3", "43", "bea")
    third = a.launch("1.1", "44", "carla", "grade-receiver-44")
    upload = a.client.post(f"/activities/{a.activity}/submissions", headers=a.headers(first),
                           files={"file": ("draft.pdf", b"%PDF-1.6 test", "application/pdf")})
    assert upload.status_code == 200 and "grade-receiver" not in upload.text
    result = upload.json()["submission"]["file_submission"]
    assert "file_path" not in result
    url = f"/submissions/{result['id']}/members"
    assert a.client.get(url, headers=a.headers(second)).status_code == 404
    joined = a.client.post("/submissions/join", params={"activity_id": a.activity},
                           json={"group_code": result["group_code"]}, headers=a.headers(second))
    assert joined.status_code == 200 and "lis_result_sourcedid" not in joined.text
    for headers in (a.headers(first), a.headers(second), a.instructor()):
        people = a.client.get(url, headers=headers)
        assert people.status_code == 200
        assert {person["student_id"] for person in people.json()} == {key(first), key(second)}
        assert all(set(person) == {"student_id", "student_name"} for person in people.json())
    assert a.client.get(url, headers=a.headers(third)).status_code == 404
    for headers in (a.headers(first), a.headers(second)):
        me = a.client.get("/submissions/me", params={"activity_id": a.activity}, headers=headers)
        assert me.status_code == 200 and "lis_result_sourcedid" not in me.text and "file_path" not in me.text
    teacher = a.instructor()
    listing = a.client.get(f"/activities/{a.activity}/submissions", headers=teacher)
    assert listing.status_code == 200 and "lis_result_sourcedid" not in listing.text
    assert a.client.post(f"/activities/{a.activity}/submissions", headers=teacher,
                         files={"file": ("draft.pdf", b"%PDF-1.6 test", "application/pdf")}).status_code == 403


def test_individual_work_has_no_learner_roster_and_legacy_tokens_need_relaunch(assessment):
    a = assessment
    first = a.launch("1.1", "42", "ada", "target")
    view = a.upload(first)
    roster = "/submissions/" + view["file_submission"]["id"] + "/members"
    assert a.client.get(roster, headers=a.headers(first)).status_code == 404
    old = lti_router.lamb_auth.create_token(dict(lti_type="file_eval", lti_activity_id=a.activity,
        lti_user_email=lti_router.manager.generate_student_email("ada", "57"),
        lti_lms_instance=SCHOOL, lti_lms_user_id="42", is_instructor=False))
    result = a.client.get("/submissions/me", params={"activity_id": a.activity},
                          headers={"Authorization": "Bearer " + old})
    assert result.status_code == 401 and "reopen" in result.json()["detail"].lower()


def test_instructor_grade_limits_keep_the_previous_mark_and_gradebook_safe(assessment):
    a = assessment
    student = a.launch("1.1", "42", "sam", "recipient")
    upload = a.upload(student)
    file_id = upload["file_submission"]["id"]
    headers = a.instructor()
    api = f"/grades/{file_id}"
    saved = None
    for valid in (0, 10, 7.5):
        body = {"score": valid, "seen": saved, "acknowledged_failure": valid < 5}
        assert a.client.post(api, headers=headers, json=body).status_code == 200
        saved = {"score": valid}
    for invalid in (-0.1, 10.1, "NaN", "Infinity", "", None, True, False):
        assert a.client.post(api, headers=headers, json={"score": invalid}).status_code == 422
    for text in ("1e309", "-1e309"):
        assert a.client.post(api, headers={**headers, "Content-Type": "application/json"},
                             content='{"score":' + text + '}').status_code == 422
    for invalid in (float("inf"), float("nan"), -1, 11, True):
        with pytest.raises(ValueError):
            a.mark(upload, invalid)
    assert a.service.grade_svc.get_grade_by_submission(file_id)["score"] == 7.5
    with a.lms.db.get_connection() as conn:
        conn.execute("UPDATE mod_file_eval_grades SET score=11 WHERE file_submission_id=?", (file_id,))
    assert a.batch()["error_code"] == "invalid_score" and a.sent == []


def test_a_late_save_never_replaces_the_grade_of_another_teacher(assessment):
    a = assessment
    file_id = a.upload(a.launch("1.1", "42", "sam", "recipient"))["file_submission"]["id"]
    a.service.grade_svc.upsert_ai_grade(file_id, 6, "Proposal")
    ana, joan = a.instructor(), a.instructor()

    def save(who, score, comment, **more):
        return a.client.post(f"/grades/{file_id}", headers=who, json={"score": score, "comment": comment, **more})

    def saved():
        grade = a.service.grade_svc.get_grade_by_submission(file_id)
        return grade["score"], grade["comment"]

    # Both opened it without a final grade, and save in the same second.
    assert save(joan, 7, "Joan").status_code == 200
    late = save(ana, 9, "Ana")
    assert late.status_code == 409 and late.json()["detail"]["code"] == "grade_changed"
    assert saved() == (7, "Joan")
    # A change of the comment alone counts.
    assert save(joan, 7, "Joan again", seen={"score": 7, "comment": "Joan"}).status_code == 200
    assert save(ana, 9, "Ana", seen={"score": 7, "comment": "Joan"}).status_code == 409
    assert saved() == (7, "Joan again")
    # Ana has now seen it and decides.
    assert save(ana, 9, "Ana", seen={"score": 7, "comment": "Joan again"}).status_code == 200
    assert saved() == (9, "Ana")


def test_a_failing_grade_saved_one_by_one_needs_its_own_confirmation(assessment):
    a = assessment
    file_id = a.upload(a.launch("1.1", "42", "sam", "recipient"))["file_submission"]["id"]
    a.service.grade_svc.upsert_ai_grade(file_id, 4.9, "Proposal")
    headers, path = a.instructor(), f"/grades/{file_id}"
    refused = a.client.post(path, headers=headers, json={"score": 4.9, "comment": "Edited"})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "failure_not_acknowledged"
    assert a.service.grade_svc.get_grade_by_submission(file_id)["score"] is None
    assert a.client.post(path, headers=headers, json={"score": 4.9, "acknowledged_failure": True}).status_code == 200
    # It is confirmed already. Correcting the comment does not ask again; another failing grade does.
    seen = {"score": 4.9, "comment": None}
    assert a.client.post(path, headers=headers, json={"score": 4.9, "comment": "Better", "seen": seen}).status_code == 200
    seen["comment"] = "Better"
    assert a.client.post(path, headers=headers, json={"score": 3, "seen": seen}).status_code == 422
    assert a.client.post(path, headers=headers, json={"score": 5, "seen": seen}).status_code == 200


def test_confirm_exact_displayed_proposals_and_keep_manual_grades(assessment):
    a = assessment
    endpoint = f"/grades/activity/{a.activity}/accept-ai-grades"
    instructor = a.instructor()
    files, proposals = [], []
    for n in range(6):
        item = a.upload(a.launch("1.1", str(n + 11), "learner" + str(n), "dest" + str(n)))
        fid = item["file_submission"]["id"]
        files.append(fid)
        a.service.grade_svc.upsert_ai_grade(fid, 5 + n, "First suggestion")
        proposals.append({"file_submission_id": fid, "ai_score": 5 + n, "ai_comment": "First suggestion"})
    with a.lms.db.get_connection() as conn:
        conn.execute("UPDATE mod_file_eval_submissions SET evaluation_status='completed'")
        conn.execute("UPDATE mod_file_eval_submissions SET evaluation_status='processing' WHERE id=?", (files[4],))
    a.service.grade_svc.create_or_update_grade(files[1], 0, "Teacher decision")
    a.service.grade_svc.upsert_ai_grade(files[2], 7, "Updated feedback")
    a.service.grade_svc.upsert_ai_grade(files[3], 10, "First suggestion")
    # The last proposal was on a different page. Reject unbounded or repeated requests.
    for body in (None, {}, {"proposals": []}, {"proposals": proposals[:1] * 2},
                 {"proposals": [dict(proposals[0], ai_score=11)]}):
        assert a.client.post(endpoint, headers=instructor, json=body).status_code == 422
    reviewed = {"proposals": proposals[:-1]}
    reply = a.client.post(endpoint, headers=instructor, json=reviewed)
    assert reply.status_code == 200 and reply.json() == {"success": True, "accepted": 1, "skipped": 4}
    grades = [a.service.grade_svc.get_grade_by_submission(fid) for fid in files]
    assert [g["score"] for g in grades] == [5, 0, None, None, None, None]
    assert grades[1]["comment"] == "Teacher decision"
    assert a.client.post(endpoint, headers=instructor, json=reviewed).json()["accepted"] == 0
    assert a.sent == []


def test_assessment_launch_is_short_lived_bound_to_view_and_never_uses_a_query_token(assessment):
    a = assessment
    raw = a.lms.on11("57", user="learner", login="learner")
    page = urlsplit(raw.headers["location"])
    ticket = parse_qs(page.fragment)["launch"][0]
    form = {"view": parse_qs(page.query)["view"][0], "ticket": ticket}
    exchange = f"/activities/{a.activity}/session"
    assert a.client.post(exchange, data=form, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert a.client.post(exchange, data=dict(form, view="another-tab")).status_code == 401
    assert a.client.post("/activities/765/session", data=form).status_code == 401
    with a.lms.db.get_connection() as conn:
        row, = conn.execute(f"SELECT digest, claims FROM {a.lms.db.table_prefix}launch_tickets").fetchall()
        assert ticket not in str(tuple(row))
        conn.execute(f"UPDATE {a.lms.db.table_prefix}launch_tickets SET expires_at=1")
    assert a.client.post(exchange, data=form).status_code == 401
    auth = a.instructor()
    url = f"/activities/{a.activity}/submissions"
    assert a.client.get(url, params={"token": auth["Authorization"][7:]}).status_code == 401
    assert a.client.get(url, headers=auth).status_code == 200


def test_withdrawing_the_login_clears_the_label_without_replacing_work(assessment):
    a = assessment
    first = a.launch("1.1", "42", "original", "first")
    before = a.upload(first)
    anonymous = a.launch("1.1", "42", "", "updated")
    assert key(first) == key(anonymous)
    current = a.service.get_student_submission(a.activity, key(first))
    assert before["file_submission"]["id"] == current["file_submission"]["id"]
    assert current["student_submission"]["student_name"] is None
    a.mark(before, 8)
    assert a.batch()["sent"] == 1
    assert a.sent == [("1.1", "updated", 8)]


def test_grade_column_changes_while_waiting_for_the_grade_service(assessment, monkeypatch):
    from lamb.lti13 import grades

    a = assessment
    pupil = a.launch("1.3", "42", "ada")
    a.mark(a.upload(pupil), 8)
    a.mark(a.upload(a.launch("1.1", "43", "bea", "dest43")), 7)

    def column_change(*args):
        with a.lms.db.get_connection() as conn:
            conn.execute("UPDATE T_lti13_grade_endpoints SET endpoint='{}' WHERE student_email=?", (key(pupil),))
        return "test"

    monkeypatch.setattr(grades, "access_token", column_change)
    batch = a.batch()
    assert batch["error_code"] == "stale_grade" and batch["sent"] == batch["failed"] == 1
    assert a.sent == [("1.1", "dest43", 7)]
