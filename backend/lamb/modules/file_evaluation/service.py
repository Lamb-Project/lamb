"""
Submission & group service for the file_evaluation module.

Handles file uploads, group join flow, and query views.
Activity config lives in ``lti_activities.setup_config`` JSON.
"""
import uuid
import secrets
import string
import time as _time
import json
from typing import Optional, Dict, Any, List
from lamb.database_manager import LambDatabaseManager
from lamb.system_time import zone_name
from . import submission_policy as policy
from lamb.logging_config import get_logger
from . import learners
from .storage_service import FileStorageService
from .grade_service import GradeService
from .publication import published_grade
from .replacement import move_members, previous_review

logger = get_logger(__name__, component="FILE_EVAL")

GROUP_PREFIX_MAP = {
    'en': 'GROUP',
    'es': 'GRUPO',
    'ca': 'GRUP',
    'eu': 'TALDEA',
}


def _now() -> int:
    return int(_time.time())


def _dict_factory(cursor, row):
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


def _norm_student_name(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_setup_config(activity: Dict[str, Any]) -> Dict[str, Any]:
    """Return setup_config as a dict; tolerate bytes, NULL, or already-parsed dict."""
    raw = activity.get("setup_config")
    if raw is None:
        raw = "{}"
    if isinstance(raw, (bytes, bytearray, memoryview)):
        raw = bytes(raw).decode("utf-8", errors="replace")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


class FileEvalService:
    def __init__(self):
        self.db = LambDatabaseManager()
        self.grade_svc = GradeService()

    # ── Setup config helpers ──────────────────────────────────────────────

    def get_setup_config(self, activity_id: int) -> Dict[str, Any]:
        conn = self.db.get_connection()
        if not conn:
            return {}
        try:
            conn.row_factory = _dict_factory
            tbl = f"{self.db.table_prefix}lti_activities"
            row = conn.execute(f"SELECT setup_config FROM {tbl} WHERE id = ?", (activity_id,)).fetchone()
            if not row:
                return {}
            return _parse_setup_config(row)
        finally:
            conn.close()

    def submission_limit(self, activity_id, conn=None, size=0, *, started_at=None):
        """Check the current activity before reading a PDF and again under the write lock."""
        if conn is None:
            from contextlib import closing
            with closing(self.db.get_connection()) as reader:
                reader.row_factory = _dict_factory
                return self.submission_limit(activity_id, reader, size, started_at=started_at)
        tbl = f"{self.db.table_prefix}lti_activities"
        row = conn.execute(f"SELECT setup_config FROM {tbl} WHERE id=? AND status='active'", (activity_id,)).fetchone()
        if not row:
            raise ValueError("Activity not found")
        return policy.check(conn, self.db.table_prefix, activity_id, _parse_setup_config(row), size, started_at=started_at)

    def get_activity_info(self, activity_id: int) -> Dict[str, Any]:
        """Return activity info including description, deadline, course, owner, and org.

        Uses ``lti_activities`` columns and ``setup_config`` JSON.  The returned
        dict is consumed directly by the frontend grading view header.

        Shape::

            {
                "title":          str,
                "description":    str | None,
                "deadline":       str | int | None,  # ISO date or epoch timestamp
                "course_name":    str,
                "context_title":  str,
                "created_at":     int | None,    # Unix seconds
                "owner_display":  str,           # owner_name or owner_email fallback
                "org_name":       str,
            }
        """
        conn = self.db.get_connection()
        if not conn:
            return {}
        try:
            conn.row_factory = _dict_factory
            tbl = f"{self.db.table_prefix}lti_activities"
            row = conn.execute(
                f"SELECT activity_name, context_title, setup_config, created_at, "
                f"owner_name, owner_email, organization_id FROM {tbl} WHERE id = ?",
                (activity_id,),
            ).fetchone()
            if not row:
                return {}

            cfg = _parse_setup_config(row)

            org_name = ""
            org_id = row.get("organization_id")
            if org_id:
                org = self.db.get_organization_by_id(org_id)
                if org:
                    org_name = org.get("name", "")

            owner_display = row.get("owner_name") or row.get("owner_email") or ""

            status = policy.state(cfg)
            deadline = cfg.get("deadline")
            if not status["deadline_needs_review"]:
                deadline = policy.validate_deadline(deadline)
            return {
                "description": cfg.get("description"),
                "deadline": deadline,
                "timezone": zone_name(self.db),
                **status,
                "upload_limit_bytes": policy.limit_bytes(conn, self.db.table_prefix, activity_id),
                "course_name": row.get("context_title") or "",
                "context_title": row.get("context_title") or "",
                "title": row.get("activity_name"),
                "created_at": row.get("created_at"),
                "owner_display": owner_display,
                "org_name": org_name,
            }
        finally:
            conn.close()

    # ── Create submission ─────────────────────────────────────────────────

    def create_submission(
        self,
        activity_id: int,
        student_id: str,
        file_name: str,
        file_bytes: bytes,
        file_type: str,
        lis_result_sourcedid: Optional[str] = None,
        student_note: Optional[str] = None,
        student_name: Optional[str] = None,
        *,
        started_at: Optional[float] = None,
        creation=None,
        previous=None,
    ) -> Dict[str, Any]:
        if started_at is None:
            started_at = policy.now()
        conn = self.db.get_connection()
        if not conn:
            raise RuntimeError("No DB connection")
        fs_id = str(uuid.uuid4())
        stored = None
        old = None
        committed = False
        try:
            conn.row_factory = _dict_factory
            tbl = f"{self.db.table_prefix}lti_activities"
            self.submission_limit(activity_id, conn, len(file_bytes), started_at=started_at)
            # Stage durably before taking the shared SQLite write lock.
            stored = FileStorageService.save_submission_file(
                activity_id=activity_id, submission_id=fs_id,
                file_name=file_name, file_bytes=file_bytes,
            )
            replay = None
            if creation:
                cur = conn.cursor()
                cur.row_factory = None
                replay = creation.begin(cur, self.db.table_prefix)
            else:
                conn.execute("BEGIN IMMEDIATE")
            activity = conn.execute(f"SELECT * FROM {tbl} WHERE id=? AND status='active'", (activity_id,)).fetchone()
            if not activity:
                raise ValueError("Activity not found")
            policy.check(conn, self.db.table_prefix, activity_id, _parse_setup_config(activity),
                         len(file_bytes), started_at=started_at)
            lis_result_sourcedid, display_name = learners.current_details(
                conn, activity_id, student_id, lis_result_sourcedid, _norm_student_name(student_name)
            )
            existing = conn.execute(
                "SELECT * FROM mod_file_eval_student_submissions WHERE student_id=? AND activity_id=?",
                (student_id, activity_id),
            ).fetchone()
            current = existing["file_submission_id"] if existing else "none"
            if replay:
                if not existing or current != replay:
                    raise ValueError("This upload has been replaced. Reopen the submission.")
                return self._build_submission_view(conn, current, existing["id"])
            if previous is not None and previous != current:
                raise ValueError("A different submission was saved. Reopen it before replacing it.")
            if existing:
                ss_id = existing["id"]
                old = conn.execute(
                    "SELECT * FROM mod_file_eval_submissions WHERE id=? AND activity_id=?",
                    (existing["file_submission_id"], activity_id),
                ).fetchone()
                if not old or old["uploaded_by"] != student_id:
                    raise ValueError("Only the original uploader can replace this submission.")
                group_code = old["group_code"]
                group_name = old["group_display_name"]
                maximum = old["max_group_members"]
            else:
                ss_id = str(uuid.uuid4())
                cfg = _parse_setup_config(activity)
                kind = cfg.get("submission_type") or cfg.get("activity_type", "individual")
                group_code, group_name, maximum = None, None, 1
                if kind == "group":
                    group_code = self._generate_group_code(conn)
                    group_name = self._generate_group_display_name(conn, activity_id, cfg.get("language", "en"))
                    maximum = cfg.get("max_group_size") or 1
            now = int(started_at)
            conn.execute(
                """INSERT INTO mod_file_eval_submissions
                   (id, activity_id, file_name, file_path, file_size, file_type,
                    uploaded_by, uploaded_at, group_code, group_display_name, max_group_members, student_note)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (fs_id, activity_id, file_name, stored, len(file_bytes), file_type,
                 student_id, now, group_code, group_name, maximum, (student_note or "").strip() or None),
            )
            if old:
                move_members(conn, old, fs_id, ss_id, lis_result_sourcedid, display_name)
            else:
                conn.execute(
                    """INSERT INTO mod_file_eval_student_submissions
                       (id, file_submission_id, student_id, activity_id, lis_result_sourcedid, joined_at, student_name)
                       VALUES (?,?,?,?,?,?,?)""",
                    (ss_id, fs_id, student_id, activity_id, lis_result_sourcedid, now, display_name),
                )
            if creation:
                creation.record(conn, self.db.table_prefix, fs_id)
            view = self._build_submission_view(conn, fs_id, ss_id)
            conn.commit()
            committed = True
            return view
        finally:
            conn.close()
            if committed and old:
                FileStorageService.delete_path(old["file_path"])
            elif not committed and stored:
                FileStorageService.delete_path(stored)

    # ── Join group ────────────────────────────────────────────────────────

    def join_group(
        self,
        activity_id: int,
        group_code: str,
        student_id: str,
        lis_result_sourcedid: Optional[str] = None,
        student_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        conn = self.db.get_connection()
        if not conn:
            raise RuntimeError("No DB")
        try:
            conn.row_factory = _dict_factory
            conn.execute("BEGIN IMMEDIATE")
            self.submission_limit(activity_id, conn)
            lis_result_sourcedid, display_name = learners.current_details(
                conn, activity_id, student_id, lis_result_sourcedid, _norm_student_name(student_name)
            )

            fs = conn.execute(
                "SELECT * FROM mod_file_eval_submissions WHERE group_code = ? AND activity_id = ?",
                (group_code, activity_id),
            ).fetchone()
            if not fs:
                raise ValueError("Invalid group code")

            members = conn.execute(
                "SELECT COUNT(*) AS c FROM mod_file_eval_student_submissions WHERE file_submission_id = ?",
                (fs["id"],),
            ).fetchone()["c"]
            if members >= fs["max_group_members"]:
                raise ValueError("Group is full")

            existing = conn.execute(
                "SELECT id, file_submission_id FROM mod_file_eval_student_submissions WHERE student_id = ? AND activity_id = ?",
                (student_id, activity_id),
            ).fetchone()
            if existing:
                if existing["file_submission_id"] == fs["id"]:
                    raise ValueError("Already a member of this group")
                raise ValueError("Already submitted to this activity")

            ss_id = str(uuid.uuid4())
            conn.execute(
                """INSERT INTO mod_file_eval_student_submissions
                   (id, file_submission_id, student_id, activity_id, lis_result_sourcedid, joined_at, student_name)
                   VALUES (?,?,?,?,?,?,?)""",
                (ss_id, fs["id"], student_id, activity_id, lis_result_sourcedid, _now(), display_name),
            )
            view = self._build_submission_view(conn, fs["id"], ss_id)
            conn.commit()
            return view
        finally:
            conn.close()

    # ── Queries ───────────────────────────────────────────────────────────

    def get_student_submission(self, activity_id: int, student_id: str, *, receipt=None) -> Optional[Dict[str, Any]]:
        conn = self.db.get_connection()
        if not conn:
            return None
        try:
            conn.row_factory = _dict_factory
            conn.execute("BEGIN")
            ss = conn.execute(
                "SELECT * FROM mod_file_eval_student_submissions WHERE activity_id = ? AND student_id = ?",
                (activity_id, student_id),
            ).fetchone()
            if not ss:
                return None
            if receipt and not conn.execute(f"""SELECT 1 FROM {self.db.table_prefix}creation_requests
                    WHERE owner=? AND operation=? AND request_id=? AND resource_id=? AND expires_at>?""",
                    (*receipt.identity, ss["file_submission_id"], _now())).fetchone():
                return None
            return self._build_submission_view(conn, ss["file_submission_id"], ss["id"])
        finally:
            conn.close()

    def get_submissions_by_activity(self, activity_id: int) -> List[Dict[str, Any]]:
        conn = self.db.get_connection()
        if not conn:
            return []
        try:
            conn.row_factory = _dict_factory
            conn.execute("BEGIN")
            file_subs = conn.execute(
                """SELECT fs.*, a.heartbeat FROM mod_file_eval_submissions fs
                     LEFT JOIN mod_file_eval_attempts a ON a.file_submission_id=fs.id
                    WHERE fs.activity_id=? ORDER BY fs.uploaded_at DESC""",
                (activity_id,),
            ).fetchall()

            previous = {row["file_submission_id"]: previous_review(row) for row in conn.execute(
                """SELECT pr.* FROM mod_file_eval_previous_reviews pr JOIN mod_file_eval_submissions fs
                     ON fs.id=pr.file_submission_id WHERE fs.activity_id=?""", (activity_id,))}
            result = []
            from .evaluation_service import expired
            now = _now()
            for fs in file_subs:
                if expired(fs, now):
                    fs["evaluation_status"] = "timeout"
                fs.pop("heartbeat")
                grade = conn.execute("SELECT * FROM mod_file_eval_grades WHERE file_submission_id=?",
                                     (fs["id"],)).fetchone()
                members = conn.execute(
                    """SELECT ss.id, ss.file_submission_id, ss.activity_id, ss.student_id, ss.student_name,
                              ss.joined_at, ss.sent_to_moodle, ss.sent_to_moodle_at,
                              l.student_id IS NULL AS identity_review
                         FROM mod_file_eval_student_submissions ss
                         LEFT JOIN mod_file_eval_learners l
                           ON ss.activity_id=l.activity_id AND ss.student_id=l.student_id
                        WHERE ss.file_submission_id=?""", (fs["id"],),
                ).fetchall()
                result.append({
                    "file_submission": fs,
                    "grade": grade,
                    "previous_review": previous.get(fs["id"]),
                    "members": members,
                    "member_count": len(members),
                })
            return result
        finally:
            conn.close()

    def get_group_members(self, file_submission_id: str, *, member_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Only the activity instructor or an actual member may read a group's roster."""
        conn = self.db.get_connection()
        if not conn:
            raise RuntimeError("No DB connection")
        try:
            conn.row_factory = _dict_factory
            return conn.execute(
                """SELECT person.student_id, person.student_name
                     FROM mod_file_eval_student_submissions person
                     JOIN mod_file_eval_submissions fs
                       ON fs.id=person.file_submission_id AND fs.activity_id=person.activity_id
                    WHERE fs.id=? AND (? IS NULL OR (fs.group_code IS NOT NULL AND EXISTS (
                          SELECT 1 FROM mod_file_eval_student_submissions mine
                           WHERE mine.file_submission_id=fs.id AND mine.activity_id=fs.activity_id
                             AND mine.student_id=?)))""",
                (file_submission_id, member_id, member_id),
            ).fetchall()
        finally:
            conn.close()

    # ── Dashboard stats ───────────────────────────────────────────────────

    def get_dashboard_stats(self, activity_id: int) -> Dict[str, Any]:
        conn = self.db.get_connection()
        if not conn:
            return {}
        try:
            conn.row_factory = _dict_factory
            total = conn.execute(
                "SELECT COUNT(*) AS c FROM mod_file_eval_submissions WHERE activity_id = ?",
                (activity_id,),
            ).fetchone()["c"]

            evaluated = conn.execute(
                "SELECT COUNT(*) AS c FROM mod_file_eval_submissions WHERE activity_id = ? AND evaluation_status = 'completed'",
                (activity_id,),
            ).fetchone()["c"]

            graded = conn.execute(
                """SELECT COUNT(*) AS c FROM mod_file_eval_grades g
                   JOIN mod_file_eval_submissions fs ON g.file_submission_id = fs.id
                   WHERE fs.activity_id = ? AND g.score IS NOT NULL""",
                (activity_id,),
            ).fetchone()["c"]

            sent = conn.execute(
                "SELECT COUNT(*) AS c FROM mod_file_eval_student_submissions WHERE activity_id = ? AND sent_to_moodle = 1",
                (activity_id,),
            ).fetchone()["c"]

            return {"total_submissions": total, "evaluated": evaluated, "graded": graded, "sent_to_moodle": sent}
        finally:
            conn.close()

    # ── Helpers ───────────────────────────────────────────────────────────

    def _build_submission_view(self, conn, fs_id: str, ss_id: str) -> Dict[str, Any]:
        fs = conn.execute("SELECT * FROM mod_file_eval_submissions WHERE id = ?", (fs_id,)).fetchone()
        ss = conn.execute("SELECT * FROM mod_file_eval_student_submissions WHERE id = ?", (ss_id,)).fetchone()
        grade = published_grade(conn, ss)
        ss.pop("lis_result_sourcedid", None)
        member_count = conn.execute(
            "SELECT COUNT(*) AS c FROM mod_file_eval_student_submissions WHERE file_submission_id = ?",
            (fs_id,),
        ).fetchone()["c"]
        is_leader = (fs["uploaded_by"] == ss["student_id"]) and fs.get("group_code") is not None
        return {
            "file_submission": fs,
            "student_submission": ss,
            "grade": grade,
            "is_group_leader": is_leader,
            "member_count": member_count,
        }

    @staticmethod
    def _generate_group_code(conn) -> str:
        while True:
            code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8))
            exists = conn.execute(
                "SELECT 1 FROM mod_file_eval_submissions WHERE group_code = ?", (code,),
            ).fetchone()
            if not exists:
                return code

    @staticmethod
    def _generate_group_display_name(conn, activity_id: int, language: str) -> str:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM mod_file_eval_submissions WHERE activity_id = ? AND group_code IS NOT NULL",
            (activity_id,),
        ).fetchone()
        number = (row["c"] if isinstance(row, dict) else row[0]) + 1
        prefix = GROUP_PREFIX_MAP.get(language, "GROUP")
        return f"{prefix}_{number}"
