"""Restart, replacement and ownership checks for supervised assessment."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier, Event

import pytest

from lamb import access_keys
from lamb.modules.file_evaluation import evaluation_service, grade_service, service
from lamb.modules.file_evaluation.document_extractor import DocumentExtractor
from lamb.modules.file_evaluation.evaluator_client import EvaluatorClient
from tests.test_file_evaluation_replacement import activity  # noqa: F401


@pytest.fixture
def classroom(activity, monkeypatch):
    now = [12000000]
    monkeypatch.setattr(evaluation_service, "_now", lambda: now[0])
    monkeypatch.setattr(service, "_now", lambda: now[0])
    monkeypatch.setattr(access_keys, "for_activity", lambda db, aid: object())
    monkeypatch.setattr(DocumentExtractor, "extract_text_from_file", lambda file: file)
    monkeypatch.setattr(EvaluatorClient, "parse_evaluation_response", lambda x: x)
    submissions = [activity.submit(who=who)["file_submission"]["id"] for who in ("one", "two", "three")]
    return activity, submissions, now


def expire(now):
    now[0] += evaluation_service.EVALUATION_TIMEOUT_SECONDS + 1


def run_batch(service, request):
    return asyncio.run(service.process_evaluation_batch(1, request["queued_ids"], "5", request["batch_id"]))


def test_restart_before_first_file_classifies_pending_and_reclaims_once(classroom, monkeypatch):
    school, ids, now = classroom
    first = evaluation_service.EvaluationService().start_evaluation(1, ids)
    assert first["queued"] == 3
    expire(now)
    service = evaluation_service.EvaluationService()
    status = service.get_evaluation_status(1)
    assert status["overall_status"] == "completed_with_errors"
    assert status["counts"]["error"] == 3
    assert {s["status"] for s in status["submissions"]} == {"timeout"}
    assert {s["file_submission"]["evaluation_status"] for s in school.svc.get_submissions_by_activity(1)} == {"timeout"}
    barrier = Barrier(2)

    def retry():
        barrier.wait(timeout=3)
        return evaluation_service.EvaluationService().start_evaluation(1, ids, resume_only=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = [pool.submit(retry) for _ in range(2)]
        queued, noop = sorted((a.result(), b.result()), key=lambda x: -x["queued"])
    assert queued["queued_ids"] == ids
    assert noop["already_processing"] == ids and noop["queued"] == 0
    calls = []

    async def evaluate(text, *args, **kwargs):
        calls.append(text)
        return {"success": True, "score": 8, "comment": "Reviewed"}

    monkeypatch.setattr(EvaluatorClient, "evaluate_text", evaluate)
    assert len(run_batch(service, first)["errors"]) == 3 and not calls
    assert run_batch(service, queued)["created"] == 3
    assert run_batch(service, queued)["created"] == 0
    assert len(calls) == 3
    assert service.start_evaluation(1, ids, resume_only=True)["queued"] == 0
    assert service.get_evaluation_status(1)["overall_status"] == "completed"
    assert service.start_evaluation(1, [ids[0]])["queued"] == 1


def test_repeated_restarts_preserve_finished_proposals_and_ignore_late_result(classroom, monkeypatch):
    school, ids, now = classroom
    service = evaluation_service.EvaluationService()
    seen = []

    async def interrupt(text, *args, **kwargs):
        seen.append(text)
        if len(seen) % 2 == 0:
            raise asyncio.CancelledError
        return {"success": True, "score": 6, "comment": "Saved"}

    monkeypatch.setattr(EvaluatorClient, "evaluate_text", interrupt)
    first = service.start_evaluation(1, ids)
    with pytest.raises(asyncio.CancelledError):
        run_batch(service, first)
    assert [s["status"] for s in sorted(service.get_evaluation_status(1)["submissions"],
            key=lambda s: ids.index(s["file_submission_id"]))] == ["completed", "processing", "pending"]
    expire(now)
    second = service.start_evaluation(1, ids)
    assert second["queued_ids"] == ids[1:] and second["kept_completed"] == ids[:1]
    with pytest.raises(asyncio.CancelledError):
        run_batch(service, second)
    expire(now)
    third = service.start_evaluation(1, ids)
    assert third["queued_ids"] == ids[2:] and third["kept_completed"] == ids[:2]
    assert service._take(1, ids[2], third["batch_id"])
    with pytest.raises(grade_service.SupersededEvaluation):
        school.grade.upsert_ai_grade(ids[2], 0, "Too late", batch_id=second["batch_id"])
    service._mark_error(ids[2], second["batch_id"], "Too late")
    assert school.grade.get_grade_by_submission(ids[2]) is None
    assert service.get_evaluation_status(1)["counts"]["processing"] == 1
    school.grade.upsert_ai_grade(ids[2], 9, "Finished", batch_id=third["batch_id"])
    assert [school.grade.get_grade_by_submission(i)["ai_score"] for i in ids] == [6, 6, 9]


def test_two_retries_while_first_evaluation_blocks_the_event_loop(classroom, monkeypatch):
    school, ids, now = classroom
    service = evaluation_service.EvaluationService()
    renewed = Event()
    original = service._renew
    # Shorten just the renewal interval. Time advances manually.
    monkeypatch.setattr(evaluation_service, "EVALUATION_TIMEOUT_SECONDS", 0.25)

    def renew(batch_id):
        original(batch_id)
        renewed.set()

    monkeypatch.setattr(service, "_renew", renew)
    first = service.start_evaluation(1, ids)
    seen = []

    async def evaluate(text, *args, **kwargs):
        if not seen:
            for _ in range(2):
                now[0] += 360
                renewed.clear()
                assert renewed.wait(timeout=3)
                assert service.get_evaluation_status(1)["counts"]["error"] == 0
                retry = evaluation_service.EvaluationService().start_evaluation(1, ids)
                assert retry["already_processing"] == ids and retry["queued"] == 0
        seen.append(text)
        return {"success": True, "score": 7, "comment": "Only once"}

    monkeypatch.setattr(EvaluatorClient, "evaluate_text", evaluate)
    assert run_batch(service, first) == {"created": 3, "updated": 0, "errors": []}
    assert len(set(seen)) == 3


def test_legacy_unowned_pending_and_processing_follow_original_start_time(classroom):
    school, ids, now = classroom
    service = evaluation_service.EvaluationService()
    with closing(school.connect()) as conn, conn:
        conn.executemany("UPDATE mod_file_eval_submissions SET evaluation_status=?, evaluation_started_at=? WHERE id=?",
                         [("pending", None, ids[0]), ("processing", now[0], ids[1])])
    assert service.start_evaluation(1, ids, resume_only=True)["queued_ids"] == ids[:1]
    expire(now)
    assert service.start_evaluation(1, ids, resume_only=True)["queued_ids"] == ids[:2]
    assert service.get_evaluation_status(1)["counts"]["not_started"] == 1
