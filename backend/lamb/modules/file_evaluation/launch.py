"""Short assessment handoffs for LMS, newly configured and Creator launches."""
from contextlib import closing
from datetime import timedelta
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode

from fastapi import HTTPException

from lamb import activity_access, auth
from lamb.lti13.store import session_active


LIFETIME = 90


def _digest(ticket):
    return hashlib.sha256(ticket.encode()).hexdigest()


def page_url(db, public_base, activity_id, token, *, instructor, language=None):
    """The fragment is removed before the first API call. Only a digest is stored for redemption."""
    claims = auth.decode_token(token)
    if (not claims or claims.get("lti_type") not in ("dashboard", "file_eval")
            or claims.get("lti_activity_id") != activity_id):
        raise HTTPException(403, "Reopen the assessment from your course.")
    now = int(time.time())
    ticket = secrets.token_urlsafe(32)
    view = secrets.token_urlsafe(18)
    with closing(db.get_connection()) as conn, conn:
        conn.execute("DELETE FROM mod_file_eval_launches WHERE expires_at<=?", (now,))
        conn.execute("""INSERT INTO mod_file_eval_launches
                        (digest, activity_id, view_id, claims, expires_at) VALUES (?,?,?,?,?)""",
                     (_digest(ticket), activity_id, view, json.dumps(claims), now + LIFETIME))
    params = {"activity_id": activity_id, "view": view}
    if language:
        params["lang"] = language
    page = "grading" if instructor else "upload"
    return f"{public_base}/m/file-eval/{page}?{urlencode(params)}#launch={ticket}"


def redeem(db, activity_id, view, ticket):
    """Exactly one redemption, including when two workers handle the same navigation."""
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT claims FROM mod_file_eval_launches
                              WHERE digest=? AND activity_id=? AND view_id=? AND expires_at>?""",
                           (_digest(ticket), activity_id, view, int(time.time()))).fetchone()
        if row:
            conn.execute("DELETE FROM mod_file_eval_launches WHERE digest=?", (_digest(ticket),))
    if not row:
        raise HTTPException(401, "Please reopen the assessment from your course.")
    claims = json.loads(row[0])
    remaining = claims["exp"] - time.time()
    if remaining <= 1 or not session_active(claims) or not activity_access.valid_activity_session(db, claims):
        raise HTTPException(403, "Activity access is no longer available")
    # Keep the original session limit and LMS launch time, including on Creator return.
    return auth.create_token(claims, expires_delta=timedelta(seconds=int(remaining)))
