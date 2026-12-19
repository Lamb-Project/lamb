"""
Grade CRUD service for the file_evaluation module.

All database operations use raw SQL via ``LambDatabaseManager.get_connection()``.
Dual grading model: AI proposes (ai_score/ai_comment), professor finalises (score/comment).
"""
import math
import uuid
import time
from typing import Optional, Dict, Any
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger
from .replacement import require_current

logger = get_logger(__name__, component="FILE_EVAL")


def _now() -> int:
    return int(time.time())


def valid_score(score) -> bool:
    return type(score) in (float, int) and 0 <= score <= 10 and math.isfinite(score)


class SupersededEvaluation(RuntimeError):
    """The result belongs to an earlier attempt at this submission."""


class GradeService:
    def __init__(self):
        self.db = LambDatabaseManager()

    # ── Read ──────────────────────────────────────────────────────────────

    def get_grade_by_submission(self, file_submission_id: str) -> Optional[Dict[str, Any]]:
        conn = self.db.get_connection()
        if not conn:
            return None
        try:
            conn.row_factory = _dict_factory
            row = conn.execute(
                "SELECT * FROM mod_file_eval_grades WHERE file_submission_id = ?",
                (file_submission_id,),
            ).fetchone()
            return row
        finally:
            conn.close()

    # ── Create / Update professor grade ───────────────────────────────────

    def create_or_update_grade(
        self,
        file_submission_id: str,
        score: float,
        comment: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not valid_score(score):
            raise ValueError("Enter a grade from 0 to 10.")
        conn = self.db.get_connection()
        if not conn:
            raise RuntimeError("No DB connection")
        try:
            conn.row_factory = _dict_factory
            conn.execute("BEGIN IMMEDIATE")
            require_current(conn, file_submission_id)
            existing = conn.execute(
                "SELECT id FROM mod_file_eval_grades WHERE file_submission_id = ?",
                (file_submission_id,),
            ).fetchone()

            now = _now()
            if existing:
                conn.execute(
                    """UPDATE mod_file_eval_grades
                       SET score = ?, comment = ?, updated_at = ?
                     WHERE file_submission_id = ?""",
                    (score, comment, now, file_submission_id),
                )
                return _commit_grade(conn, file_submission_id)

            grade_id = str(uuid.uuid4())
            conn.execute(
                """INSERT INTO mod_file_eval_grades
                   (id, file_submission_id, score, comment, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (grade_id, file_submission_id, score, comment, now, now),
            )
            return _commit_grade(conn, file_submission_id)
        finally:
            conn.close()

    # ── Create / Update AI grade ──────────────────────────────────────────

    def upsert_ai_grade(
        self,
        file_submission_id: str,
        ai_score: Optional[float],
        ai_comment: Optional[str],
        *,
        batch_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if ai_score is not None and not valid_score(ai_score):
            raise ValueError("The proposed grade is outside 0 to 10.")
        conn = self.db.get_connection()
        if not conn:
            raise RuntimeError("No DB connection")
        try:
            conn.row_factory = _dict_factory
            conn.execute("BEGIN IMMEDIATE")
            require_current(conn, file_submission_id)
            if batch_id is not None:
                # The grade and completed flag commit together. A late reply cannot
                # finish a new teacher retry that now owns the same submission.
                finished = conn.execute(
                    """UPDATE mod_file_eval_submissions SET evaluation_status='completed', evaluation_error=NULL
                        WHERE id=? AND evaluation_status='processing' AND EXISTS (
                          SELECT 1 FROM mod_file_eval_attempts WHERE file_submission_id=? AND batch_id=?)""",
                    (file_submission_id, file_submission_id, batch_id),
                )
                if not finished.rowcount:
                    raise SupersededEvaluation("A different evaluation now owns this submission.")
            existing = conn.execute(
                "SELECT id FROM mod_file_eval_grades WHERE file_submission_id = ?",
                (file_submission_id,),
            ).fetchone()

            now = _now()
            if existing:
                conn.execute(
                    """UPDATE mod_file_eval_grades
                       SET ai_score = ?, ai_comment = ?, ai_evaluated_at = ?, updated_at = ?
                     WHERE file_submission_id = ?""",
                    (ai_score, ai_comment, now, now, file_submission_id),
                )
            else:
                grade_id = str(uuid.uuid4())
                conn.execute(
                    """INSERT INTO mod_file_eval_grades
                       (id, file_submission_id, ai_score, ai_comment, ai_evaluated_at, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (grade_id, file_submission_id, ai_score, ai_comment, now, now, now),
                )
            return _commit_grade(conn, file_submission_id)
        finally:
            conn.close()

    def accept_ai_grades_for_activity(self, activity_id: int, proposals) -> int:
        """Accept only the displayed proposals that still match the teacher's confirmation."""
        if not proposals:
            return 0
        conn = self.db.get_connection()
        if not conn:
            raise RuntimeError("No DB connection")
        try:
            now = _now()
            accepted = 0
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                for proposal in proposals:
                    if not valid_score(proposal.ai_score):
                        raise ValueError("The proposed grade is outside 0 to 10.")
                    cursor = conn.execute(
                        """UPDATE mod_file_eval_grades
                              SET score = ai_score, comment = ai_comment, updated_at = ?
                            WHERE file_submission_id = ? AND score IS NULL AND coalesce(comment, '') = ''
                              AND ai_score = ? AND ai_comment IS ?
                              AND file_submission_id IN (
                                  SELECT id FROM mod_file_eval_submissions WHERE activity_id = ?
                                    AND evaluation_status = 'completed'
                              )""", (now, proposal.file_submission_id, proposal.ai_score,
                                     proposal.ai_comment, activity_id),
                    )
                    accepted += cursor.rowcount
            return accepted
        finally:
            conn.close()


def _commit_grade(conn, file_submission_id: str) -> Dict[str, Any]:
    # Read the exact version we wrote before releasing the SQLite lock. A
    # replacement may remove it as soon as the transaction has committed.
    grade = conn.execute(
        "SELECT * FROM mod_file_eval_grades WHERE file_submission_id = ?",
        (file_submission_id,),
    ).fetchone()
    if grade is None:
        raise RuntimeError("Grade write did not produce a row")
    conn.commit()
    return grade


def _dict_factory(cursor, row):
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}
