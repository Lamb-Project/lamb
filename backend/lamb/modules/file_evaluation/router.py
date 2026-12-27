"""
API router for the file_evaluation module.

Mounted at ``/lamb/v1/modules/file_evaluation/`` by the module system.
JWT auth uses the same ``lamb.auth`` tokens issued by ``lti_router.py``.
"""
from fastapi import APIRouter, HTTPException, Form, BackgroundTasks, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from .launch import redeem
from . import submission_policy as policy
from lamb.creation_request import CreationRequest
import os
import json
import sqlite3

from lamb import auth as lamb_auth, activity_access, lti_onboarding
from lamb.logging_config import get_logger

from .service import FileEvalService
from .storage_service import FileStorageService
from .grade_service import GradeService
from .evaluation_service import EvaluationService
from .lti_passback import LTIGradePassback
from .schemas import (
    AcceptGrades,
    GradeUpdate,
    GroupCodeSubmission,
    StartEvaluationRequest,
)

logger = get_logger(__name__, component="FILE_EVAL")

router = APIRouter(tags=["file_evaluation"])

_service = FileEvalService()
_grade_svc = GradeService()
_eval_svc = EvaluationService()


# ── JWT dependency ────────────────────────────────────────────────────────

FILE_EVAL_TOKEN_TYPES = ("file_eval", "dashboard")


@router.post("/activities/{activity_id}/session")
def redeem_session(activity_id: int, request: Request,
                   view: str = Form(..., max_length=64), ticket: str = Form(..., max_length=128)):
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Reopen the assessment from your course.")
    token = redeem(_service.db, activity_id, view, ticket)
    return JSONResponse({"token": token}, headers={"Cache-Control": "no-store"})


def _decode_jwt(request: Request) -> dict:
    """Assessment clients keep the reusable credential in the Authorization header."""
    auth = request.headers.get("Authorization", "")
    raw_token = auth[7:] if auth.startswith("Bearer ") else ""
    if not raw_token:
        raise HTTPException(status_code=401, detail="Missing token")

    payload = lamb_auth.decode_token(raw_token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    # Creator sessions and other modules' tokens carry the same signature; they are not ours.
    if payload.get("lti_type") not in FILE_EVAL_TOKEN_TYPES:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    return payload


def _require_instructor(payload: dict):
    if not payload.get("is_instructor") and payload.get("lti_type") != "dashboard":
        raise HTTPException(status_code=403, detail="Instructor access required")


def _require_learner(payload: dict) -> str:
    if payload.get("lti_type") != "file_eval" or payload.get("is_instructor") or not payload.get("lti_user_email"):
        raise HTTPException(403, "Learner access required")
    from .learners import require_session
    require_session(_service.db, payload)
    return payload["lti_user_email"]


def _student_view(result):
    if not result:
        return result
    # The download endpoint resolves the path on the server.
    return {**result, "file_submission": {
        field: value for field, value in result["file_submission"].items() if field not in ("file_path", "evaluation_error")
    }}


def _assert_activity(payload: dict, activity_id: int):
    """Reject tokens not bound to this activity, for students and instructors alike."""
    tid = payload.get("lti_activity_id")
    if tid is None or int(tid) != int(activity_id):
        raise HTTPException(status_code=403, detail="Activity does not match token")
    if not payload.get("lti_resource_link_id"):
        raise HTTPException(status_code=401, detail="Please reopen the assessment from the LMS.")
    if not activity_access.valid_activity_session(_service.db, payload):
        raise HTTPException(status_code=403, detail="Activity access is no longer available")


def _lookup_submission_activity_id(file_submission_id: str) -> int:
    """Resolve activity_id for a file submission; 404 if missing."""
    conn = _service.db.get_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection failed")
    try:
        conn.row_factory = lambda c, r: dict(zip([col[0] for col in c.description], r))
        row = conn.execute(
            "SELECT activity_id FROM mod_file_eval_submissions WHERE id = ?",
            (file_submission_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Submission not found")
        return int(row["activity_id"])
    finally:
        conn.close()


# ── Activity view (for student or instructor) ─────────────────────────────

@router.get("/activities/{activity_id}/view")
async def get_activity_view(activity_id: int, request: Request):
    payload = _decode_jwt(request)
    is_instructor = payload.get("is_instructor") or payload.get("lti_type") in ("dashboard",)

    if is_instructor:
        _require_instructor(payload)
    _assert_activity(payload, activity_id)

    student_id = None if is_instructor else _require_learner(payload)
    cfg = _service.get_setup_config(activity_id)
    activity_info = _service.get_activity_info(activity_id)

    activity = activity_access.activity_by_id(_service.db, activity_id)
    if not activity or activity.get('activity_type') != 'file_evaluation':
        raise HTTPException(404, 'Supervised Assessment activity not found')
    activity_info.update(activity_access.context(_service.db, activity))
    activity_info['can_manage'] = bool(is_instructor)
    activity_info['is_owner'] = bool(is_instructor and activity_access.owner_for_payload(_service.db, activity, payload))

    if is_instructor:
        if lti_onboarding.grading_creator_access(activity, payload):
            from lamb.lti_activity_manager import LtiActivityManager
            activity_info['creator_access'] = lti_onboarding.creator_access(_service.db, LtiActivityManager(), payload)
        subs = _service.get_submissions_by_activity(activity_id)
        stats = _service.get_dashboard_stats(activity_id)
        return {"activity_id": activity_id, "setup_config": cfg, "activity_info": activity_info, "submissions": subs, "stats": stats}

    sub = _service.get_student_submission(activity_id, student_id)
    return {"activity_id": activity_id, "setup_config": cfg, "activity_info": activity_info, "submission": _student_view(sub), "can_submit":
            sub is None and not activity_info.get("submissions_closed")}


@router.put("/activities/{activity_id}/setup-config")
async def update_setup_config(
    activity_id: int,
    request: Request,
    body: dict,
):
    """Update setup_config for an activity (evaluator_id, deadline, submission_type, etc.)."""
    payload = _decode_jwt(request)
    _require_instructor(payload)
    _assert_activity(payload, activity_id)

    activity = activity_access.activity_by_id(_service.db, activity_id)
    if not activity or activity.get('activity_type') != 'file_evaluation':
        raise HTTPException(404, 'Supervised Assessment activity not found')
    if 'evaluator_id' in body:
        creator = activity_access.selection_account(_service.db, activity, payload)
        activity_access.validate_assistants(_service.db, activity, creator, [body['evaluator_id']], evaluator=True)

    # Allowed fields to update
    allowed_fields = {"evaluator_id", "description", "deadline", "submission_type", "max_group_size", "language",
                      "assignment_to_evaluator"}
    updates = {k: v for k, v in body.items() if k in allowed_fields}
    if "deadline" in updates:
        try:
            updates["deadline"] = policy.validate_deadline(updates["deadline"])
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
    if "assignment_to_evaluator" in updates and updates["assignment_to_evaluator"] not in ("system_prompt", "submission", "none"):
        raise HTTPException(status_code=400, detail="assignment_to_evaluator must be system_prompt, submission or none")

    if not updates:
        raise HTTPException(status_code=400, detail="No valid fields to update")

    conn = _service.db.get_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection failed")
    try:
        conn.row_factory = lambda c, r: dict(zip([col[0] for col in c.description], r))
        tbl = f"{_service.db.table_prefix}lti_activities"

        # Serialize partial changes. A description-only edit must preserve a
        # new deadline committed in another window while this request waited.
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(f"SELECT setup_config FROM {tbl} WHERE id = ? AND status='active'",
                           (activity_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Activity not found")

        current_cfg = row.get("setup_config")
        if isinstance(current_cfg, (bytes, bytearray, memoryview)):
            current_cfg = bytes(current_cfg).decode("utf-8", errors="replace")
        if isinstance(current_cfg, str):
            try:
                current_cfg = json.loads(current_cfg) if current_cfg else {}
            except (json.JSONDecodeError, TypeError):
                current_cfg = {}
        if not isinstance(current_cfg, dict):
            current_cfg = {}

        # Merge updates
        current_cfg.update(updates)

        conn.execute(
            f"UPDATE {tbl} SET setup_config = ? WHERE id = ?",
            (json.dumps(current_cfg), activity_id),
        )
        conn.commit()

        return {"success": True, "setup_config": current_cfg}
    finally:
        conn.close()


# ── Submissions ───────────────────────────────────────────────────────────

PDF_ONLY = "Only PDF files can be submitted. Save your document as PDF and upload it again."


UPLOAD_OVERHEAD = 16 * 1024
UPLOAD_SCHEMA = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "required": ["file"], "properties": {
        "file": {"type": "string", "format": "binary"}, "student_note": {"type": "string"},
    },
}}}}}


def _closed(exc):
    return HTTPException(409, detail={"code": "assessment_closed", "message": str(exc)})


def _oversize(limit):
    return HTTPException(413, detail={"code": "pdf_too_large", "limit_bytes": limit,
                                     "message": str(policy.SubmissionTooLarge(limit))})


async def _read_pdf(request, limit):
    """Check admission before multipart parsing. Bound both the envelope and the PDF."""
    declared = request.headers.get("content-length", "")
    if not declared.isdigit():
        raise HTTPException(411, "The upload must state its length")
    if len(declared) > 16 or int(declared) > limit + UPLOAD_OVERHEAD:
        raise _oversize(limit)
    async with request.form(max_files=1, max_fields=1) as form:
        file = form.get("file")
        note = form.get("student_note")
        if not hasattr(file, "read") or (note is not None and not isinstance(note, str)):
            raise HTTPException(422, "Send one PDF and an optional text note.")
        name = file.filename or ""
        if not name.lower().endswith(".pdf"):
            raise HTTPException(400, detail=PDF_ONLY)
        if file.size is not None and file.size > limit:
            raise _oversize(limit)
        content = await file.read(limit + 1)
        if len(content) > limit:
            raise _oversize(limit)
        if not content.lstrip(b"\xef\xbb\xbf\r\n\t ").startswith(b"%PDF-"):
            raise HTTPException(400, detail=PDF_ONLY)
        return name, content, "application/pdf", note


def _disposition(name):
    """An ASCII fallback for old clients and the exact name for the rest (RFC 6266)."""
    from urllib.parse import quote
    plain = "".join(c if " " <= c < "\x7f" and c not in '"\\' else "_" for c in name)
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


def _upload_request(request, activity_id, student_id, content=None):
    return CreationRequest.read(request, {"id": student_id}, f"assessment.upload.{activity_id}", content)


@router.post("/activities/{activity_id}/submissions", openapi_extra=UPLOAD_SCHEMA)
async def upload_submission(activity_id: int, request: Request):
    # The server sees the request before reading the multipart body.
    started_at = policy.now()
    payload = _decode_jwt(request)
    _assert_activity(payload, activity_id)
    student_id = _require_learner(payload)
    display_name = (payload.get("lti_display_name") or "").strip() or None

    try:
        limit = _service.submission_limit(activity_id, started_at=started_at)
        filename, content, content_type, student_note = await _read_pdf(request, limit)
        import hashlib
        previous = request.headers.get("X-Previous-Submission")
        receipt = _upload_request(request, activity_id, student_id,
                                  [filename, hashlib.sha256(content).hexdigest(), student_note, previous])
        result = _service.create_submission(
            creation=receipt, previous=previous,
            activity_id=activity_id,
            student_id=student_id,
            file_name=filename,
            file_bytes=content,
            started_at=started_at,
            file_type=content_type,
            student_note=student_note,
            student_name=display_name,
        )
    except HTTPException:
        raise
    except policy.SubmissionClosed as exc:
        raise _closed(exc) from exc
    except policy.SubmissionTooLarge as exc:
        raise _oversize(exc.limit) from exc
    except ValueError as e:
        msg = str(e)
        code = 404 if "not found" in msg.lower() else 409
        raise HTTPException(status_code=code, detail=msg) from e
    except sqlite3.IntegrityError as e:
        logger.warning("file_eval submission constraint: %s", e)
        raise HTTPException(
            status_code=409,
            detail="Could not save submission (duplicate or invalid data).",
        ) from e
    except sqlite3.OperationalError as e:
        logger.exception("file_eval DB operational error on submission")
        raise HTTPException(status_code=503, detail=str(e)) from e
    except OSError as e:
        logger.exception("file_eval file store error")
        raise HTTPException(status_code=500, detail=f"Could not store file: {e}") from e
    except Exception:
        logger.exception("file_eval unexpected error on submission")
        raise
    return {"success": True, "submission": _student_view(result)}


@router.get("/activities/{activity_id}/submissions")
async def list_submissions(activity_id: int, request: Request):
    payload = _decode_jwt(request)
    _require_instructor(payload)
    _assert_activity(payload, activity_id)
    return _service.get_submissions_by_activity(activity_id)


@router.get("/submissions/me")
async def my_submission(request: Request, activity_id: int = Query(...)):
    payload = _decode_jwt(request)
    _assert_activity(payload, activity_id)
    student_id = _require_learner(payload)
    receipt = _upload_request(request, activity_id, student_id)
    sub = _service.get_student_submission(activity_id, student_id, receipt=receipt)
    if not sub:
        raise HTTPException(status_code=404, detail="No submission found")
    return _student_view(sub)


@router.post("/submissions/join")
async def join_group(request: Request, body: GroupCodeSubmission, activity_id: int = Query(...)):
    payload = _decode_jwt(request)
    _assert_activity(payload, activity_id)
    student_id = _require_learner(payload)
    display_name = (payload.get("lti_display_name") or "").strip() or None
    try:
        result = _service.join_group(
            activity_id=activity_id,
            group_code=body.group_code,
            student_id=student_id,
            student_name=display_name,
        )
    except policy.SubmissionClosed as exc:
        raise _closed(exc) from exc
    except ValueError as e:
        msg = str(e)
        _join_error_map = {
            "Invalid group code": (404, "invalid_group_code"),
            "Group is full": (409, "group_full"),
            "Already a member of this group": (409, "already_in_group"),
            "Already submitted to this activity": (409, "already_submitted_activity"),
        }
        status, code = _join_error_map.get(msg, (409, "join_error"))
        raise HTTPException(status_code=status, detail={"code": code, "message": msg}) from e
    return {"success": True, "submission": _student_view(result)}


@router.get("/submissions/{file_submission_id}/members")
async def get_members(file_submission_id: str, request: Request):
    payload = _decode_jwt(request)
    _assert_activity(payload, _lookup_submission_activity_id(file_submission_id))
    teacher = payload.get("is_instructor") or payload.get("lti_type") == "dashboard"
    members = _service.get_group_members(file_submission_id, member_id=None if teacher else _require_learner(payload))
    if not members:
        raise HTTPException(status_code=404, detail="Group not found")
    return members


@router.get("/submissions/my-file/download")
async def download_file(request: Request, activity_id: int = Query(...)):
    payload = _decode_jwt(request)
    _assert_activity(payload, activity_id)
    student_id = _require_learner(payload)
    sub = _service.get_student_submission(activity_id, student_id)
    if not sub:
        raise HTTPException(status_code=404, detail="No submission")

    file_path = FileStorageService.resolve_path(sub["file_submission"]["file_path"])
    if not file_path or not os.path.isfile(file_path):
        raise HTTPException(status_code=404, detail="File not found on disk")

    file_name = sub["file_submission"]["file_name"]

    def iterfile():
        with open(file_path, "rb") as fh:
            yield from iter(lambda: fh.read(65536), b"")

    return StreamingResponse(
        iterfile(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": _disposition(file_name)},
    )


@router.get("/submissions/{file_submission_id}/download")
async def download_submission_by_id(file_submission_id: str, request: Request):
    """Download a specific submission file by file_submission_id (for instructors)."""
    payload = _decode_jwt(request)
    _require_instructor(payload)

    conn = _service.db.get_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection failed")
    try:
        conn.row_factory = lambda c, r: dict(zip([col[0] for col in c.description], r))
        fs = conn.execute(
            "SELECT * FROM mod_file_eval_submissions WHERE id = ?",
            (file_submission_id,),
        ).fetchone()
        if not fs:
            raise HTTPException(status_code=404, detail="Submission not found")

        _assert_activity(payload, int(fs["activity_id"]))

        file_path = FileStorageService.resolve_path(fs.get("file_path", ""))
        if not file_path or not os.path.isfile(file_path):
            logger.warning("File not found on disk for submission %s: %s", file_submission_id, fs.get("file_path"))
            raise HTTPException(status_code=404, detail="File not found on disk")

        file_name = fs.get("file_name", "download")

        def iterfile():
            with open(file_path, "rb") as fh:
                yield from iter(lambda: fh.read(65536), b"")

        return StreamingResponse(
            iterfile(),
            media_type="application/octet-stream",
            headers={"Content-Disposition": _disposition(file_name)},
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error downloading submission %s: %s", file_submission_id, exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Download failed") from exc
    finally:
        conn.close()


# ── Evaluation ────────────────────────────────────────────────────────────

@router.post("/activities/{activity_id}/evaluate")
async def start_evaluation(
    activity_id: int,
    body: StartEvaluationRequest,
    background_tasks: BackgroundTasks,
    request: Request,
):
    payload = _decode_jwt(request)
    _require_instructor(payload)
    _assert_activity(payload, activity_id)

    cfg = _service.get_setup_config(activity_id)
    evaluator_id = cfg.get("evaluator_id")
    if not evaluator_id:
        raise HTTPException(status_code=400, detail="No evaluator configured for this activity")

    start_result = _eval_svc.start_evaluation(activity_id, body.file_submission_ids, resume_only=body.resume_only)
    if not start_result.get("success"):
        raise HTTPException(status_code=400, detail=start_result.get("message", "Failed"))

    queued_ids = start_result.get("queued_ids", [])
    batch_id = start_result.pop("batch_id")
    if queued_ids:
        background_tasks.add_task(_eval_svc.process_evaluation_batch, activity_id, queued_ids, evaluator_id, batch_id)

    return start_result


@router.get("/activities/{activity_id}/evaluation-status")
async def evaluation_status(activity_id: int, request: Request):
    payload = _decode_jwt(request)
    _require_instructor(payload)
    _assert_activity(payload, activity_id)
    return _eval_svc.get_evaluation_status(activity_id)


# ── Grades ────────────────────────────────────────────────────────────────

@router.post("/grades/{file_submission_id}")
async def update_grade(file_submission_id: str, body: GradeUpdate, request: Request):
    payload = _decode_jwt(request)
    _require_instructor(payload)
    _assert_activity(payload, _lookup_submission_activity_id(file_submission_id))
    from .grade_service import FailureNotAcknowledged, GradeChanged
    from .replacement import SubmissionReplaced
    try:
        grade = _grade_svc.create_or_update_grade(
            file_submission_id, body.score, body.comment, seen=body.seen and body.seen.model_dump(),
            acknowledged_failure=body.acknowledged_failure)
    except GradeChanged as exc:
        raise HTTPException(status_code=409, detail={"code": "grade_changed", "message": str(exc)}) from exc
    except FailureNotAcknowledged as exc:
        raise HTTPException(status_code=422, detail={"code": "failure_not_acknowledged", "message": str(exc)}) from exc
    except SubmissionReplaced as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"success": True, "grade": grade}


@router.post("/grades/activity/{activity_id}/accept-ai-grades")
async def accept_ai_grades(activity_id: int, body: AcceptGrades, request: Request):
    payload = _decode_jwt(request)
    _require_instructor(payload)
    _assert_activity(payload, activity_id)
    count = _grade_svc.accept_ai_grades_for_activity(activity_id, body.proposals)
    return {"success": True, "accepted": count, "skipped": len(body.proposals) - count}


# ── Grade sync to Moodle ─────────────────────────────────────────────────

@router.post("/activities/{activity_id}/grades/sync")
def sync_grades(activity_id: int, request: Request):
    payload = _decode_jwt(request)
    _require_instructor(payload)
    _assert_activity(payload, activity_id)
    result = LTIGradePassback.send_activity_grades(activity_id)
    return result
