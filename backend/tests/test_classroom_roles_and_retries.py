"""Regression checks at the classroom boundary, with local fixtures and a test connector."""
import uuid

import pytest

from tests.test_assessment_learner import assessment  # noqa: F401
from tests.test_lti_one_installation import lms  # noqa: F401
from tests.test_conversations import enter, new_chat, place, stored  # noqa: F401


@pytest.mark.parametrize("version", ["1.1", "1.3"])
def test_marks_and_grade_return_are_instructor_actions(assessment, version):
    a = assessment
    student = a.launch(version, "42", "sam", "recipient")
    submission = a.upload(student)["file_submission"]["id"]
    a.service.grade_svc.upsert_ai_grade(submission, 7, "Evidence in section 2")
    with a.lms.db.get_connection() as conn:
        conn.execute("UPDATE mod_file_eval_submissions SET evaluation_status='completed' WHERE id=?", (submission,))
    proposal = {"file_submission_id": submission, "ai_score": 7, "ai_comment": "Evidence in section 2"}
    accept = f"/grades/activity/{a.activity}/accept-ai-grades"
    sync = f"/activities/{a.activity}/grades/sync"
    edit = f"/grades/{submission}"
    child = a.headers(student)
    teacher = a.instructor()
    review = {"proposals": [proposal]}
    manual = {"score": 8, "comment": "Reviewed by the teacher.",
              "seen": {"score": 7, "comment": "Evidence in section 2"}}
    initial = a.service.grade_svc.get_grade_by_submission(submission)

    assert a.client.post(accept, headers=child, json=review).status_code == 403
    assert a.client.post(edit, headers=child, json=manual).status_code == 403
    assert a.service.grade_svc.get_grade_by_submission(submission) == initial
    assert a.client.post(accept, headers=teacher, json=review).json()["accepted"] == 1
    assert a.client.post(edit, headers=teacher, json=manual).status_code == 200
    assert a.client.post(sync, headers=child).status_code == 403
    assert not a.sent
    assert a.client.post(sync, headers=teacher).status_code == 200
    destination = "recipient" if version == "1.1" else "42"
    assert a.sent == [(version, destination, 8)]
    assert a.service.grade_svc.get_grade_by_submission(submission)["score"] == 8


@pytest.mark.parametrize("repeat_id,revision", [(True, 2), (False, 0), (True, 0)])
def test_resending_or_using_an_old_revision_keeps_one_exchange(place, repeat_id, revision):
    _, api = enter(place, "retry-" + uuid.uuid4().hex)
    conversation = new_chat(place, api)
    path = f"{api}/chats/{conversation}/turn"
    first = {"content": "What is a root?", "revision": 0, "request_id": str(uuid.uuid4())}
    headers = {"x-lamb-chat": "1"}
    assert place["client"].post(path, headers=headers, json=first).status_code == 200
    previous = stored(place, conversation)
    assert previous[1] == 2 and previous[2] is None
    other = {**first, "revision": revision}
    if not repeat_id:
        other["request_id"] = str(uuid.uuid4())
    assert place["client"].post(path, headers=headers, json=other).status_code == 409
    assert stored(place, conversation) == previous
    next_turn = {**first, "revision": 2, "request_id": str(uuid.uuid4()), "content": "Give an example."}
    assert place["client"].post(path, headers=headers, json=next_turn).status_code == 200
    assert stored(place, conversation)[1] == 4
