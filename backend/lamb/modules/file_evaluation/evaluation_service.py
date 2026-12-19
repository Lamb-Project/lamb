"""
Background evaluation service for the file_evaluation module.

Manages evaluation status, queues, batch processing, and timeout handling.
"""
import time as _time
from contextlib import closing, contextmanager
from threading import Event, Thread
from uuid import uuid4
from typing import List, Dict, Any
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="FILE_EVAL")

STATUS_PENDING = 'pending'
STATUS_PROCESSING = 'processing'
STATUS_COMPLETED = 'completed'
STATUS_ERROR = 'error'

EVALUATION_TIMEOUT_SECONDS = 300  # 5 minutes


def _now() -> int:
    return int(_time.time())


def _dict_factory(cursor, row):
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


def expired(row, now):
    """Earlier releases have a start time only, including for files still pending."""
    if row["evaluation_status"] not in (STATUS_PENDING, STATUS_PROCESSING):
        return False
    last = row.get("heartbeat") or row.get("evaluation_started_at") or 0
    return last <= now - EVALUATION_TIMEOUT_SECONDS


class EvaluationService:

    def __init__(self):
        self.db = LambDatabaseManager()

    # ── Status ────────────────────────────────────────────────────────────

    def get_evaluation_status(self, activity_id: int) -> Dict[str, Any]:
        conn = self.db.get_connection()
        if not conn:
            return {"overall_status": "error", "counts": {}, "submissions": []}
        try:
            conn.row_factory = _dict_factory
            subs = conn.execute(
                """SELECT fs.id, fs.group_code, fs.group_display_name, fs.file_name,
                          fs.evaluation_status, fs.evaluation_started_at, fs.evaluation_error, attempt.heartbeat
                     FROM mod_file_eval_submissions fs
                     LEFT JOIN mod_file_eval_attempts attempt ON attempt.file_submission_id=fs.id
                    WHERE fs.activity_id=?""",
                (activity_id,),
            ).fetchall()

            counts = {"total": len(subs), "pending": 0, "processing": 0, "completed": 0, "error": 0, "not_started": 0}
            items = []
            now = _now()

            for s in subs:
                status = s["evaluation_status"] or "not_started"
                if expired(s, now):
                    status = "timeout"

                bucket = status if status in counts else ("error" if status == "timeout" else "not_started")
                counts[bucket] = counts.get(bucket, 0) + 1

                items.append({
                    "file_submission_id": s["id"],
                    "file_name": s["file_name"],
                    "group_code": s.get("group_code"),
                    "group_display_name": s.get("group_display_name"),
                    "status": status,
                    "error": s.get("evaluation_error"),
                    "started_at": s.get("evaluation_started_at"),
                })

            if counts["processing"] > 0 or counts["pending"] > 0:
                overall = "in_progress"
            elif counts["error"] > 0:
                overall = "completed_with_errors"
            elif counts["completed"] > 0:
                overall = "completed"
            else:
                overall = "idle"

            return {"overall_status": overall, "counts": counts, "submissions": items}
        finally:
            conn.close()

    # ── Start (mark as pending) ───────────────────────────────────────────

    def start_evaluation(
        self, activity_id: int, file_submission_ids: List[str], *, resume_only: bool = False,
    ) -> Dict[str, Any]:
        if not file_submission_ids:
            return {"success": False, "message": "No submissions found", "queued": 0}
        batch = uuid4().hex
        with closing(self.db.get_connection()) as conn, conn:
            conn.row_factory = _dict_factory
            conn.execute("BEGIN IMMEDIATE")
            placeholders = ",".join("?" for _ in file_submission_ids)
            subs = conn.execute(
                f"""SELECT fs.id, fs.evaluation_status, fs.evaluation_started_at, a.heartbeat
                      FROM mod_file_eval_submissions fs
                      LEFT JOIN mod_file_eval_attempts a ON a.file_submission_id=fs.id
                     WHERE fs.activity_id=? AND fs.id IN ({placeholders}) ORDER BY fs.rowid""",
                (activity_id, *file_submission_ids),
            ).fetchall()
            if not subs:
                return {"success": False, "message": "No submissions found", "queued": 0}
            now = _now()
            queued, already, kept = [], [], []
            # A second interruption can leave finished work from several attempts.
            # A teacher resuming an old view must never restart an already finished file.
            interrupted = any(s["evaluation_status"] in (STATUS_PENDING, STATUS_PROCESSING) for s in subs)
            for s in subs:
                if s["evaluation_status"] in (STATUS_PENDING, STATUS_PROCESSING) and not expired(s, now):
                    already.append(s["id"])
                elif s["evaluation_status"] == STATUS_COMPLETED and (resume_only or interrupted):
                    kept.append(s["id"])
                elif not resume_only or expired(s, now):
                    queued.append(s["id"])
            conn.executemany(
                """INSERT INTO mod_file_eval_attempts(file_submission_id, batch_id, heartbeat) VALUES (?,?,?)
                   ON CONFLICT(file_submission_id) DO UPDATE SET batch_id=excluded.batch_id, heartbeat=excluded.heartbeat""",
                [(sid, batch, now) for sid in queued],
            )
            conn.executemany(
                """UPDATE mod_file_eval_submissions SET evaluation_status='pending',
                   evaluation_started_at=?, evaluation_error=NULL WHERE id=?""",
                [(now, sid) for sid in queued],
            )
        return {"success": True, "message": f"{len(queued)} queued", "queued": len(queued),
                "queued_ids": queued, "already_processing": already, "kept_completed": kept, "batch_id": batch}

    def _renew(self, batch_id):
        with closing(self.db.get_connection()) as conn, conn:
            conn.execute("UPDATE mod_file_eval_attempts SET heartbeat=? WHERE batch_id=?", (_now(), batch_id))

    @contextmanager
    def _running(self, batch_id):
        # Extraction and some evaluator clients can block the event loop. A separate
        # heartbeat keeps the whole queue live until this task returns or is cancelled.
        stop = Event()

        def renew():
            while not stop.wait(EVALUATION_TIMEOUT_SECONDS / 5):
                try:
                    self._renew(batch_id)
                except Exception:
                    logger.exception("Could not renew an evaluation batch")

        thread = Thread(target=renew, name="assessment-heartbeat", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def _take(self, activity_id, fsid, batch_id):
        with closing(self.db.get_connection()) as conn, conn:
            conn.row_factory = _dict_factory
            claimed = conn.execute(
                """UPDATE mod_file_eval_submissions SET evaluation_status='processing', evaluation_started_at=?
                    WHERE activity_id=? AND id=? AND evaluation_status='pending' AND EXISTS (
                      SELECT 1 FROM mod_file_eval_attempts WHERE file_submission_id=? AND batch_id=?)""",
                (_now(), activity_id, fsid, fsid, batch_id),
            )
            if claimed.rowcount:
                return conn.execute("SELECT file_path FROM mod_file_eval_submissions WHERE id=?", (fsid,)).fetchone()

    # ── Process batch (runs in BackgroundTasks) ───────────────────────────

    async def process_evaluation_batch(
        self,
        activity_id: int,
        file_submission_ids: List[str],
        evaluator_id: str,
        batch_id: str,
    ) -> Dict[str, Any]:
        with self._running(batch_id):
            return await self._process(activity_id, file_submission_ids, evaluator_id, batch_id)

    async def _process(self, activity_id, file_submission_ids, evaluator_id, batch_id):
        from .evaluator_client import EvaluatorClient
        from .document_extractor import DocumentExtractor
        from .storage_service import FileStorageService
        from .grade_service import GradeService, SupersededEvaluation
        from .replacement import SubmissionReplaced

        grade_svc = GradeService()
        results: Dict[str, Any] = {"created": 0, "updated": 0, "errors": []}
        # What the students were asked to do, and where the evaluator reads it (#585).
        from .evaluator_client import placement_of
        from .service import FileEvalService
        setup = FileEvalService().get_setup_config(activity_id)
        from lamb import access_keys
        activity_key = access_keys.for_activity(self.db, activity_id)
        assignment, placement = str(setup.get("description") or ""), placement_of(setup)

        for fsid in file_submission_ids:
            sub = self._take(activity_id, fsid, batch_id)
            if not sub:
                results["errors"].append({"id": fsid, "error": "Submission replaced or no longer queued"})
                continue

            # Extract text
            try:
                text = DocumentExtractor.extract_text_from_file(
                    FileStorageService.resolve_path(sub["file_path"]) or ""
                )
                if not text or not text.strip():
                    self._mark_error(fsid, batch_id, "Could not extract text from document")
                    results["errors"].append({"id": fsid, "error": "Empty text"})
                    continue
            except Exception as exc:
                self._mark_error(fsid, batch_id, f"Text extraction: {exc}")
                results["errors"].append({"id": fsid, "error": str(exc)})
                continue

            # Call evaluator
            try:
                eval_result = await EvaluatorClient.evaluate_text(text, int(evaluator_id), assignment, placement,
                                                                 key=activity_key)
            except Exception as exc:
                self._mark_error(fsid, batch_id, f"Evaluator: {exc}")
                results["errors"].append({"id": fsid, "error": str(exc)})
                continue

            if not eval_result.get("success"):
                self._mark_error(fsid, batch_id, eval_result.get("error", "Unknown"))
                results["errors"].append({"id": fsid, "error": eval_result.get("error")})
                continue

            parsed = EvaluatorClient.parse_evaluation_response(eval_result)
            if not parsed.get("success"):
                self._mark_error(fsid, batch_id, parsed.get("error", "Parse failure"))
                results["errors"].append({"id": fsid, "error": parsed.get("error")})
                continue

            ai_score = parsed.get("score")
            ai_comment = parsed.get("comment", "")

            existing = grade_svc.get_grade_by_submission(fsid)
            try:
                grade_svc.upsert_ai_grade(fsid, ai_score, ai_comment, batch_id=batch_id)
            except SupersededEvaluation:
                results["errors"].append({"id": fsid, "error": "Evaluation superseded"})
                continue
            except SubmissionReplaced:
                results["errors"].append({"id": fsid, "error": "Submission replaced during evaluation"})
                continue
            if existing:
                results["updated"] += 1
            else:
                results["created"] += 1

        return results

    def _mark_error(self, fsid, batch_id, error):
        with closing(self.db.get_connection()) as conn, conn:
            conn.execute(
                """UPDATE mod_file_eval_submissions SET evaluation_status='error', evaluation_error=?
                    WHERE id=? AND evaluation_status='processing' AND EXISTS (
                      SELECT 1 FROM mod_file_eval_attempts WHERE file_submission_id=? AND batch_id=?)""",
                (error, fsid, fsid, batch_id),
            )
