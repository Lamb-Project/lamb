"""
Grade passback through LTI 1.1 Outcomes or LTI 1.3 AGS.

OAuth 1.0a signature generation + IMS LTI XML format ported **verbatim** from
LAMBA ``lti_service.py``. Only the credential source changed: LAMB uses
``LtiActivityManager.get_lti_credentials()`` instead of env vars.
"""
import hashlib
import hmac
import base64
import time as _time
import urllib.parse
import uuid
import requests
from xml.sax.saxutils import escape
from typing import Dict, Any, Optional
from lamb.logging_config import get_logger
from . import publication
from .grade_service import valid_score

logger = get_logger(__name__, component="FILE_EVAL")


class LTIGradePassback:
    """Send grades to Moodle via LTI 1.1 Outcome Service."""

    # ── OAuth helpers (spec-critical, do not modify) ──────────────────────

    @staticmethod
    def oauth_escape(s: str) -> str:
        return urllib.parse.quote(str(s), safe="~-._")

    @staticmethod
    def normalize_url_for_oauth(url: str) -> str:
        p = urllib.parse.urlparse(url)
        scheme = p.scheme.lower()
        netloc = p.hostname.lower() if p.hostname else ""
        port = p.port
        if port:
            if (scheme == "http" and port != 80) or (scheme == "https" and port != 443):
                netloc = f"{netloc}:{port}"
        path = p.path or "/"
        return f"{scheme}://{netloc}{path}"

    @staticmethod
    def generate_oauth_signature(method: str, url: str, params: dict, consumer_secret: str) -> str:
        encoded_params = []
        for key, value in params.items():
            ek = LTIGradePassback.oauth_escape(key)
            ev = LTIGradePassback.oauth_escape(value)
            encoded_params.append((ek, ev))
        encoded_params.sort()
        normalized_params = "&".join(f"{k}={v}" for k, v in encoded_params)

        normalized_url = LTIGradePassback.normalize_url_for_oauth(url)
        base_string = "&".join([
            method.upper(),
            LTIGradePassback.oauth_escape(normalized_url),
            LTIGradePassback.oauth_escape(normalized_params),
        ])

        signing_key = f"{LTIGradePassback.oauth_escape(consumer_secret)}&"
        hashed = hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha1)
        return base64.b64encode(hashed.digest()).decode()

    # ── XML payload (IMS LTI 1.1 spec) ───────────────────────────────────

    @staticmethod
    def create_outcome_xml(sourcedid: str, score: float, comment: str) -> str:
        message_id = str(uuid.uuid4())
        if not valid_score(score):
            raise ValueError("Enter a grade from 0 to 10.")
        normalized_score = score / 10.0
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<imsx_POXEnvelopeRequest xmlns="http://www.imsglobal.org/services/ltiv1p1/xsd/imsoms_v1p0">
    <imsx_POXHeader>
        <imsx_POXRequestHeaderInfo>
            <imsx_version>V1.0</imsx_version>
            <imsx_messageIdentifier>{escape(message_id)}</imsx_messageIdentifier>
        </imsx_POXRequestHeaderInfo>
    </imsx_POXHeader>
    <imsx_POXBody>
        <replaceResultRequest>
            <resultRecord>
                <sourcedGUID>
                    <sourcedId>{escape(sourcedid)}</sourcedId>
                </sourcedGUID>
                <result>
                    <resultScore>
                        <language>en</language>
                        <textString>{normalized_score}</textString>
                    </resultScore>
                    <resultData>
                        <text>{escape(comment)}</text>
                    </resultData>
                </result>
            </resultRecord>
        </replaceResultRequest>
    </imsx_POXBody>
</imsx_POXEnvelopeRequest>"""

    # ── Send single grade ─────────────────────────────────────────────────

    @staticmethod
    def send_grade_to_moodle(
        lis_result_sourcedid: str,
        lis_outcome_service_url: str,
        consumer_key: str,
        consumer_secret: str,
        score: float,
        comment: str = "Grade sent automatically",
    ) -> Dict[str, Any]:
        try:
            xml_payload = LTIGradePassback.create_outcome_xml(lis_result_sourcedid, score, comment)

            body_hash = hashlib.sha1(xml_payload.encode()).digest()
            oauth_body_hash = base64.b64encode(body_hash).decode()

            oauth_params = {
                "oauth_consumer_key": consumer_key,
                "oauth_nonce": str(uuid.uuid4()).replace("-", ""),
                "oauth_signature_method": "HMAC-SHA1",
                "oauth_timestamp": str(int(_time.time())),
                "oauth_version": "1.0",
                "oauth_body_hash": oauth_body_hash,
            }

            signature = LTIGradePassback.generate_oauth_signature(
                "POST", lis_outcome_service_url, oauth_params, consumer_secret,
            )
            oauth_params["oauth_signature"] = signature

            auth_parts = [f'{k}="{LTIGradePassback.oauth_escape(v)}"' for k, v in sorted(oauth_params.items())]
            auth_header = "OAuth " + ", ".join(auth_parts)

            headers = {
                "Authorization": auth_header,
                "Content-Type": "application/xml",
                "Content-Length": str(len(xml_payload.encode())),
            }

            resp = requests.post(lis_outcome_service_url, data=xml_payload.encode(), headers=headers, timeout=30)

            success = False
            error_message = None
            if resp.status_code == 200:
                if "imsx_codemajor>success" in resp.text.lower():
                    success = True
                else:
                    snippet = (resp.text or "")[:400].replace("\n", " ")
                    error_message = f"Moodle outcome XML not success: {snippet}"
            else:
                snippet = (resp.text or "")[:300].replace("\n", " ")
                error_message = f"HTTP {resp.status_code}" + (f" — {snippet}" if snippet else "")

            return {"success": success, "status_code": resp.status_code, "error_message": error_message}

        except requests.exceptions.RequestException as exc:
            msg = f"Connection error: {exc}"
            url_l = (lis_outcome_service_url or "").lower()
            if "localhost" in url_l or "127.0.0.1" in lis_outcome_service_url:
                # The pages translate the advice from the code `lms_unreachable` (#586).
                msg += " | The LMS announced an address on localhost, which the LAMB server cannot reach."
            return {"success": False, "status_code": None, "error_message": msg}
        except Exception as exc:
            return {"success": False, "status_code": None, "error_message": f"Unexpected error: {exc}"}

    # ── What went wrong, as a code the pages translate (#586) ─────────────

    @staticmethod
    def problem_code(message: Optional[str]) -> str:
        """A grade that did not reach the LMS, named so that the teacher's page can say what to
        do in its own language. The message itself stays in the result for the detail."""
        text = (message or "").lower()
        for code, marks in (
            ("invalid_score", ("enter a grade from 0 to 10",)),
            ("identity_review", ("verify the learner in the lms",)),
            ("stale_grade", ("changed during grade return",)),
            ("no_grade_service", ("no lis_outcome_service_url",)),
            ("lti_not_configured", ("lti credentials not configured",)),
            ("no_targets", ("no graded submissions",)),
            ("lms_unreachable", ("connection error",)),
            ("lms_refused_signature", ("signature",)),
            ("student_must_reopen", ("relaunch from the lms", "no validated lti 1.3 grade target")),
            ("grades_not_enabled", ("did not grant", "supplied no grade column")),
        ):
            if any(mark in text for mark in marks):
                return code
        return "other"

    # ── Bulk send for an activity ─────────────────────────────────────────

    @staticmethod
    def send_activity_grades(activity_id: int) -> Dict[str, Any]:
        """Send all finalised grades for *activity_id* to Moodle."""
        from lamb.database_manager import LambDatabaseManager
        from lamb.lti_activity_manager import LtiActivityManager

        db = LambDatabaseManager()
        manager = LtiActivityManager()
        consumer_key, consumer_secret = manager.get_lti_credentials()

        conn = db.get_connection()
        if not conn:
            return {"success": False, "error": "No DB connection", "sent": 0, "failed": 0}

        try:
            conn.row_factory = lambda c, r: {col[0]: r[i] for i, col in enumerate(c.description)}

            pfx = db.table_prefix
            activity = conn.execute(
                f"SELECT * FROM {pfx}lti_activities WHERE id = ?", (activity_id,)
            ).fetchone()
            if not activity:
                return {"success": False, "error": "Activity not found", "sent": 0, "failed": 0}

            # A learner's grade returns through the service of their most recent launch: the
            # LTI 1.3 grade service when they last came in on LTI 1.3, Basic Outcomes when on
            # LTI 1.1. An LMS that changes version changes it learner by learner (#579).
            from lamb.activity_access import scope_instance
            from lamb.lti_access import same_instance
            origin = scope_instance(db, activity.get("lms_scope")) or activity.get("lms_origin") or ""
            lis_outcome_url = activity.get("lis_outcome_service_url")

            rows = conn.execute(f"""
                SELECT ss.id AS ss_id, ss.student_id, fs.id AS file_submission_id,
                       learner.lms_user_id, learner.installation, learner.protocol,
                       CASE WHEN learner.protocol='1.1' AND learner.sourcedid=ss.lis_result_sourcedid
                            THEN learner.sourcedid END AS lis_result_sourcedid,
                       endpoint.subject AS ags_subject, endpoint.registration_id AS ags_registration,
                       endpoint.deployment_id AS ags_deployment, endpoint.endpoint AS ags_endpoint,
                       g.score, g.comment, {publication.GRADE_JSON} AS grade_json
                  FROM mod_file_eval_student_submissions ss
                  JOIN mod_file_eval_submissions fs ON ss.file_submission_id = fs.id
                  JOIN mod_file_eval_grades g ON fs.id = g.file_submission_id
                  LEFT JOIN mod_file_eval_learners learner
                    ON learner.activity_id=ss.activity_id AND learner.student_id=ss.student_id
                  LEFT JOIN {pfx}lti13_grade_endpoints endpoint
                    ON endpoint.resource_link_id=? AND endpoint.student_email=learner.student_id
                 WHERE ss.activity_id = ? AND fs.activity_id = ss.activity_id
                   AND g.score IS NOT NULL
            """, (activity["resource_link_id"], activity_id)).fetchall()
            for row in rows:
                row["resource_link_id"] = activity["resource_link_id"]
                row["outcome_url"] = lis_outcome_url
                row["lti13"] = row["protocol"] == "1.3"
                row["review"] = (
                    not row["lms_user_id"] or not same_instance(row["installation"], origin)
                    or (row["lti13"] and row["ags_subject"] not in (None, row["lms_user_id"]))
                )
            review = any(row["review"] for row in rows)
            has_target = any(row["lti13"] or (row["lis_result_sourcedid"] or "").strip() for row in rows)
            basic_outcomes_error = None
            if not consumer_key or not consumer_secret:
                basic_outcomes_error = "LTI credentials not configured"
            elif not lis_outcome_url:
                basic_outcomes_error = "No lis_outcome_service_url on activity"
            if not review and basic_outcomes_error and not any(row["lti13"] for row in rows):
                return {"success": False, "error": basic_outcomes_error, "sent": 0, "failed": len(rows),
                        "error_code": LTIGradePassback.problem_code(basic_outcomes_error)}

            if not review and not has_target:
                return {"success": False, "error": "No graded submissions with a grade-return target", "sent": 0, "failed": len(rows),
                        "error_code": "no_targets"}

            sent, failed, results = 0, 0, []
            for row in rows:
                changed = "Submission, grade or destination changed during grade return. Review the current submission before retrying."
                if row["review"]:
                    res = {"success": False, "error_message": "Verify the learner in the LMS before returning this grade."}
                elif not valid_score(row["score"]):
                    res = {"success": False, "error_message": "Enter a grade from 0 to 10."}
                elif ((row["lti13"] and not row["ags_subject"]) or
                      (not row["lti13"] and not (row["lis_result_sourcedid"] or "").strip())):
                    res = {"success": False, "error_message": "No grade target. The student must relaunch from the LMS."}
                elif not publication.current(conn, row, pfx):
                    res = {"success": False, "error_message": changed}
                elif row["lti13"]:
                    from lamb.lti13.grades import send_score
                    res = send_score(activity['resource_link_id'], row['student_id'],
                                     row['score'], row['comment'] or 'Grade sent automatically',
                                     expected_subject=row['lms_user_id'], expected_installation=row['installation'],
                                     still_current=lambda item=row: publication.current(conn, item, pfx))
                elif basic_outcomes_error:
                    res = {"success": False, "status_code": None, "error_message": basic_outcomes_error}
                else:
                    res = LTIGradePassback.send_grade_to_moodle(
                        lis_result_sourcedid=row["lis_result_sourcedid"],
                        lis_outcome_service_url=lis_outcome_url,
                        consumer_key=consumer_key,
                        consumer_secret=consumer_secret,
                        score=row["score"],
                        comment=row["comment"] or "Grade sent automatically",
                    )
                # Never hold the SQLite writer while waiting for an LMS. Commit
                # each receipt before the next request, including in a group.
                if res["success"] and not publication.confirm(conn, row, int(_time.time()), pfx):
                    res = {"success": False, "status_code": res.get("status_code"), "error_message": changed}
                err_detail = res.get("error_message")
                results.append({
                    "student_id": row["student_id"],
                    "success": res["success"],
                    "error": err_detail,
                    "error_code": None if res["success"] else LTIGradePassback.problem_code(err_detail),
                    "status_code": res.get("status_code"),
                })
                if res["success"]:
                    sent += 1
                else:
                    failed += 1
                    logger.warning(
                        "file_eval moodle passback failed student=%s status=%s err=%s",
                        row["student_id"],
                        res.get("status_code"),
                        err_detail,
                    )

            all_ok = failed == 0
            summary_error = None
            summary_code = None
            if not all_ok:
                bad = [r for r in results if not r.get("success")]
                if bad:
                    first = bad[0]
                    summary_error = f"{first.get('student_id', '?')}: {first.get('error') or 'unknown'}"
                    summary_code = first.get("error_code")
                    if len(bad) > 1:
                        summary_error += f" (+{len(bad) - 1} more)"

            return {
                "success": all_ok and sent > 0,
                "sent": sent,
                "failed": failed,
                "error": summary_error,
                "error_code": summary_code,
                "results": results,
            }

        finally:
            conn.close()
