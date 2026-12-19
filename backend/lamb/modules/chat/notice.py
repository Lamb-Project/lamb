"""One-time notice for chat activities whose teachers can read the transcripts.

lamb-0.8: when an activity has "Allow instructors to review chat transcripts" on, a student's
first launch shows what the teacher can see before the chat opens. Entering the chat is the
acceptance (Marc, 2026-10-16); it is recorded in lti_activity_users.consent_given_at and later
launches go straight in. The notice page hands a short-lived signed token to the enter route,
which never trusts form fields for identity.
"""
import os
from datetime import timedelta

from fastapi import HTTPException, APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from lamb import auth as lamb_auth
from lamb.logging_config import get_logger
from lamb.lti_problem import supported_locale
from lamb.modules.chat.notices import NOTICES
from lamb.modules.base import module_public_base

logger = get_logger(__name__, component="CHAT_MODULE")
router = APIRouter()
templates = Jinja2Templates(directory=[os.path.abspath("lamb/templates")])

SCOPE = 'chat'
PREFIX = '/lamb/v1/modules/chat'
TOKEN_TTL = 1800


def needs_notice(db_manager, activity, subject) -> bool:
    """True when the teacher can read transcripts and this student has not entered yet."""
    if not activity.get('chat_visibility_enabled'):
        return False
    from lamb.modules.chat.student import database
    with database() as (db,p):
        row=db.execute(f"SELECT consent_given_at FROM {p}lti_activity_users WHERE activity_id=? AND lms_user_id=?",
                       (activity["id"],subject)).fetchone()
    return not (row and row[0])


def make_token(activity, ctx) -> str:
    return lamb_auth.create_token({
        'scope': SCOPE, 'type': 'transcript_notice',
        'activity_id': activity['id'], 'resource_link_id': activity['resource_link_id'],
        'username': ctx.username, 'display_name': ctx.display_name, 'lms_user_id': ctx.lms_user_id,
        'lms_instance': getattr(ctx, 'lms_instance', ''),
        'locale': supported_locale(getattr(ctx, 'launch_locale', '')),
    }, expires_delta=timedelta(seconds=TOKEN_TTL))


def read_token(token):
    data = lamb_auth.decode_token(token) if token else None
    if not data or data.get('scope') != SCOPE or data.get('type') != 'transcript_notice':
        return None
    return data


def notice_page(activity, ctx) -> HTMLResponse:
    code = (supported_locale(getattr(ctx, 'launch_locale', '')) or
            supported_locale(getattr(ctx, 'browser_locale', '')) or 'en')
    return HTMLResponse(templates.get_template('chat_transcript_notice.html').render(
        identify=bool(activity.get("identify_chat_originator")),
        lang=code, notice=NOTICES[code],
        title=activity.get('activity_name') or ctx.context_title or 'this activity',
        action=f'{module_public_base()}{PREFIX}/enter',
        token=make_token(activity, ctx),
    ), headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'"})


@router.post('/enter')
async def enter(request: Request, token: str = Form('')):
    data = read_token(token)
    if not data:
        return HTMLResponse('<h2>Session expired.</h2><p>Open the activity from your course again.</p>',
                            status_code=403)
    from lamb.modules.chat import ChatModule
    module = ChatModule()
    activity = module.db_manager.get_lti_activity_by_resource_link(data['resource_link_id'])
    if not activity or activity['id'] != data['activity_id']:
        return HTMLResponse('<h2>Activity not found.</h2>', status_code=404)
    if activity.get("status") != "active":
        raise HTTPException(403, "Activity unavailable")
    from lamb.modules.chat.student import in_frame, launch
    return launch(activity, data["username"], data["display_name"], data["lms_user_id"], accepted=True,
                  lms_instance=data.get("lms_instance", ""), embedded=in_frame(request), locale=data.get("locale"))
