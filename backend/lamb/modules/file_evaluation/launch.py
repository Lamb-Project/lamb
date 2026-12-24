"""Assessment entry from the course or the activity setup page."""
from datetime import timedelta
import secrets
import time
from urllib.parse import urlencode

from fastapi import HTTPException

from lamb import activity_access, auth, launch_ticket
from lamb.lti13.store import session_active


def page_url(db, public_base, activity_id, token, *, instructor, language=None):
    """The fragment is removed before the first API call. Only a digest is stored for redemption."""
    claims = auth.decode_token(token)
    if (not claims or claims.get("lti_type") not in ("dashboard", "file_eval")
            or claims.get("lti_activity_id") != activity_id
            or (claims["lti_type"] == "dashboard" or claims.get("is_instructor", False)) != instructor):
        raise HTTPException(403, "Reopen the assessment from your course.")
    view = secrets.token_urlsafe(18)
    ticket = launch_ticket.issue(db, "file_evaluation", activity_id, claims, view_id=view)
    params = {"activity_id": activity_id, "view": view}
    if language:
        params["lang"] = language
    page = "grading" if instructor else "upload"
    return f"{public_base}/m/file-eval/{page}?{urlencode(params)}#launch={ticket}"


def redeem(db, activity_id, view, ticket):
    """Exactly one redemption, including when two workers handle the same navigation."""
    claims = launch_ticket.redeem(db, "file_evaluation", ticket, activity_id=activity_id, view_id=view)
    if not claims:
        raise HTTPException(401, "Please reopen the assessment from your course.")
    remaining = claims["exp"] - time.time()
    if remaining <= 1 or not session_active(claims) or not activity_access.valid_activity_session(db, claims):
        raise HTTPException(403, "Activity access is no longer available")
    # Keep the original session limit and LMS launch time, including on Creator return.
    return auth.create_token(claims, expires_delta=timedelta(seconds=int(remaining)))
