"""Student-only native chat. A verified LTI launch sets a scoped HttpOnly cookie."""

from contextlib import aclosing, closing, contextmanager
from datetime import timedelta
import hashlib
import json
import secrets
import sqlite3
import time
from uuid import UUID, uuid4, uuid5
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse, Response
from pydantic import BaseModel, Field
from lamb import auth
from lamb.lti_problem import supported_locale
from lamb.attachment_text import ReaderUnavailable
from lamb.database_manager import LambDatabaseManager
from lamb.modules.base import module_public_base
from lamb.native_chat import pack

router = APIRouter(prefix="/student")
PREFIX = "/lamb/v1/modules/chat/student"
COOKIE = "lamb_activity_chat"


@contextmanager
def database():
    manager = LambDatabaseManager()
    with closing(manager.get_connection()) as db:
        db.row_factory = sqlite3.Row
        with db:
            yield db, manager.table_prefix


def enrollment(activity, subject, username, display, instructor):
    """The participant of an activity is the LMS user id in that activity.

    Releases with Open WebUI named a participant after the username, so a change of the
    activity's privacy setting in the LMS left one person with two lines. Such a launch is
    never refused: it gets the line that carries this launch's username, or else the line used
    last. The name the LMS provides is remembered and refreshed at each launch that brings one;
    a launch without a name, or with the user id in its place, erases nothing.
    """
    if not subject:
        raise HTTPException(403, "The LMS must supply a participant identifier")
    now = int(time.time())
    # When the LMS shares no name, the launch carries the user id in its place. On a later
    # launch such a value must not replace a name already known; on the first one it is all there is.
    fresh_username = username if username and username != subject else None
    fresh_display = display if display and display != subject else None
    with database() as (db, p):
        db.execute("BEGIN IMMEDIATE")
        records = db.execute(
            f"""SELECT id,user_name FROM {p}lti_activity_users WHERE activity_id=? AND lms_user_id=?
            ORDER BY COALESCE(last_access_at,created_at,0) DESC, id DESC""",
            (activity["id"], subject),
        ).fetchall()
        if records:
            uid = next((r["id"] for r in records if fresh_username and r["user_name"] == fresh_username), records[0]["id"])
            db.execute(
                f"""UPDATE {p}lti_activity_users SET last_access_at=?, is_instructor=?, access_count=access_count+1,
                user_name=COALESCE(?,user_name), user_display_name=COALESCE(?,user_display_name) WHERE id=?""",
                (now, int(instructor), fresh_username, fresh_display, uid),
            )
            return uid
        address = (
            hashlib.sha256(pack([activity["id"], subject]).encode()).hexdigest()
            + "@lti.invalid"
        )
        return db.execute(
            f"""INSERT INTO {p}lti_activity_users
            (activity_id,user_email,user_name,user_display_name,lms_user_id,is_instructor,last_access_at,access_count,created_at)
            VALUES (?,?,?,?,?,?,?,1,?)""",
            (
                activity["id"],
                address,
                username or subject,
                display or username or subject,
                subject,
                int(instructor),
                now,
                now,
            ),
        ).lastrowid


def launch(
    activity,
    username,
    display_name,
    lms_user_id,
    is_instructor=False,
    *,
    accepted=False,
    lms_instance="",
    back=None,
    embedded=False,
    locale="",
):
    uid = enrollment(activity, lms_user_id, username, display_name, is_instructor)
    aid = activity["id"]
    if accepted:
        with database() as (db, p):
            db.execute(
                f"UPDATE {p}lti_activity_users SET consent_given_at=COALESCE(consent_given_at,?) WHERE id=? AND activity_id=?",
                (int(time.time()), uid, aid),
            )
    if embedded:
        return _entry_page(aid, uid, is_instructor, lms_instance, back, supported_locale(locale))
    return _signed_in(aid, uid, lms_instance, back, locale)


# What an instructor who entered from the dashboard needs to go back to it (claims of its token).
BACK_CLAIMS = ("lti_resource_link_id", "lti_activity_id", "lti_user_email", "lti_display_name", "lti_username",
               "lti_lms_user_id", "lti_lms_email", "lti_lms_instance", "lti_launched_at", "activity_creator_id")


def _cookie_options():
    secure = module_public_base().startswith("https://")
    return {"httponly": True, "secure": secure, "samesite": "none" if secure else "lax"}


def in_frame(request):
    """Treat HTML navigations without fetch metadata as possible frames on HTTP networks."""
    dest = request.headers.get("sec-fetch-dest")
    return dest in {"iframe", "frame"} or (not dest and "text/html" in request.headers.get("accept", ""))


def _chat_cookie(response, aid, *, name=COOKIE, value=None, probe=False):
    """Use a separate HTTPS partition per top-level site and the same scope on deletion.

    The deployment also supports Python before 3.14, where SimpleCookie lacks
    Partitioned. Append that attribute to the single freshly generated header.
    """
    options = _cookie_options()
    options["path"] = f"{PREFIX}/{aid}/" + ("probe" if probe else "")
    if value is None:
        response.delete_cookie(name, **options)
    else:
        response.set_cookie(name, value, **options)
    if options["secure"]:
        key, header = response.raw_headers[-1]
        assert key.lower() == b"set-cookie"
        response.raw_headers[-1] = (key, header + b"; Partitioned")


def _signed_in(aid, uid, lms_instance, back, locale=""):
    code = supported_locale(locale)
    target = f"{module_public_base()}/m/chat/student?activity={aid}"
    response = RedirectResponse(f"{target}&lang={code}" if code else target, status_code=303)
    set_session_cookie(response, aid, uid, lms_instance, back=back)
    return response


PROBE = "lamb_chat_check"
TICKET_SECONDS = 120


def _entry_page(aid, uid, is_instructor, lms_instance, back, locale=""):
    """A frame can test its cookie before the only usable session is issued.

    An opaque code crosses the form POST once. No account data, signed session,
    course name or query-string credential goes to this page or its script.
    """
    from lamb.modules.chat.notice import templates

    ticket, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(18)
    now = int(time.time())
    dashboard = pack({k: back[k] for k in BACK_CLAIMS if k in back}) if back and is_instructor else None
    with database() as (db, p):
        db.execute(f"DELETE FROM {p}chat_launches WHERE expires_at<=?", (now,))
        db.execute(f"""INSERT INTO {p}chat_launches
            (digest, activity_id, participant, instructor, lms_instance, dashboard, expires_at)
            VALUES (?,?,?,?,?,?,?)""",
            (hashlib.sha256(ticket.encode()).hexdigest(), aid, uid, int(is_instructor), lms_instance or "",
             dashboard, now + TICKET_SECONDS))
    response = HTMLResponse(templates.get_template("chat_entry.html").render(
        route=f"{PREFIX}/{aid}", ticket=ticket, nonce=nonce, lang=locale), headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                                   "connect-src 'self'; form-action 'self'; base-uri 'none'",
    })
    _chat_cookie(response, aid, name=PROBE, value="1", probe=True)
    return response


@router.get("/{activity}/probe")
def probe(activity: int, request: Request):
    """No login or personal information. Only report whether this frame retained a test cookie."""
    response = Response(status_code=204 if request.cookies.get(PROBE) == "1" else 409,
                        headers={"Cache-Control": "no-store"})
    _chat_cookie(response, activity, name=PROBE, probe=True)
    return response


@router.post("/{activity}/start")
def start(activity: int, request: Request, ticket: str = Form("", max_length=128), lang: str = Form("")):
    """Redeem an embedded launch atomically in this frame or in a new first-party tab."""
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Open the chat from your course")
    digest = hashlib.sha256(ticket.encode()).hexdigest()
    with database() as (db, p):
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(f"""SELECT h.* FROM {p}chat_launches h
            JOIN {p}lti_activity_users u ON u.id=h.participant AND u.activity_id=h.activity_id
            WHERE h.digest=? AND h.activity_id=? AND h.expires_at>? AND h.instructor=u.is_instructor""",
            (digest, activity, int(time.time()))).fetchone()
        if row:
            db.execute(f"DELETE FROM {p}chat_launches WHERE digest=?", (digest,))
    if not row:
        return HTMLResponse("<p>Chat launch expired. Open this activity from your course again.</p>",
                            status_code=403, headers={"Cache-Control": "no-store"})
    _require_participant(row["participant"], activity)
    return _signed_in(activity, row["participant"], row["lms_instance"],
                      json.loads(row["dashboard"]) if row["dashboard"] else None, lang)


def set_session_cookie(response, aid, uid, lms_instance="", back=None):
    """The pass for one activity. It lasts two hours at most and ends when the browser closes
    or the student leaves (access design of 13 December 2026, decision 25)."""
    claims = {
        "scope": "activity_chat",
        "type": "native_student_chat",
        "activity": aid,
        "participant": uid,
        "lms_instance": lms_instance,
    }
    if back:
        claims["back"] = {k: back[k] for k in BACK_CLAIMS if k in back}
    token = auth.create_token(claims, expires_delta=timedelta(hours=2))
    # No max_age: a browser-session cookie, gone when the browser closes.
    _chat_cookie(response, aid, value=token)
    response.headers["Cache-Control"] = "no-store"


def direct_login(response, user):
    account_id = user["user_id"]
    with database() as (db, p):
        db.execute("BEGIN IMMEDIATE")
        account = db.execute(
            f"""SELECT id,organization_id FROM {p}Creator_users
            WHERE id=? AND user_type='end_user' AND enabled=1""",
            (account_id,),
        ).fetchone()
        if not account:
            raise HTTPException(403, "Account unavailable")
        row = db.execute(
            f"SELECT activity_id FROM {p}direct_chat_activities WHERE account_id=?",
            (account_id,),
        ).fetchone()
        if row:
            activity_id = row[0]
        else:
            now = int(time.time())
            activity_id = db.execute(
                f"""INSERT INTO {p}lti_activities
                (resource_link_id,organization_id,activity_name,owi_group_id,owi_group_name,
                 owner_email,configured_by_email,activity_type,created_at,updated_at)
                VALUES (?,?, 'Chat','','','',?,'direct_chat',?,?)""",
                ("direct-" + str(uuid4()), account["organization_id"], "", now, now),
            ).lastrowid
            db.execute(
                f"INSERT INTO {p}direct_chat_activities VALUES (?,?)",
                (account_id, activity_id),
            )
    participant = enrollment(
        {"id": activity_id}, str(account_id), user["email"], user["name"], False
    )
    set_session_cookie(response, activity_id, participant)
    return f"/m/chat/student?activity={activity_id}"


def session(request, activity):
    data = auth.decode_token(request.cookies.get(COOKIE, "")) or {}
    if data.get("type") != "native_student_chat" or data.get("activity") != activity:
        raise HTTPException(401, "Reopen the activity from your LMS")
    if request.method != "GET" and (
        request.headers.get("x-lamb-chat") != "1"
        or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(403, "Open chat in the activity")
    return _require_participant(data["participant"], activity)


def _require_participant(uid, activity):
    with database() as (db, p):
        row = db.execute(
            f"""SELECT a.id FROM {p}lti_activity_users u JOIN {p}lti_activities a ON a.id=u.activity_id
            WHERE u.id=? AND a.id=? AND a.status='active' AND (a.activity_type='chat' OR
                (a.activity_type='direct_chat' AND EXISTS (SELECT 1 FROM {p}direct_chat_activities d
                 JOIN {p}Creator_users cu ON cu.id=d.account_id WHERE d.activity_id=a.id
                 AND cu.enabled=1 AND cu.user_type='end_user' AND cu.organization_id=a.organization_id
                 AND CAST(cu.id AS TEXT)=u.lms_user_id)))
            AND NOT EXISTS (SELECT 1 FROM {p}chat_publications cp WHERE cp.activity_id=a.id
                AND NOT EXISTS (SELECT 1 FROM {p}assistant_publish pub WHERE pub.assistant_id=cp.assistant_id
                AND pub.oauth_consumer_name=cp.publication_key))
            AND (a.chat_visibility_enabled=0 OR u.consent_given_at IS NOT NULL OR u.is_instructor=1)""",
            (uid, activity),
        ).fetchone()
        if not row:
            raise HTTPException(403, "Activity access has expired")
    return uid


def assistants(db, p, activity):
    """What the activity offers: the same list its access key opens (lamb.access_keys)."""
    from lamb.access_keys import activity_assistant_rows
    return activity_assistant_rows(db, p, activity)


def activity_key(activity):
    """The activity's access key: every conversation of this activity belongs to it."""
    from lamb import access_keys
    return access_keys.for_activity(LambDatabaseManager(), activity)


def _participant_chats(db, p, uid, activity, assigned, cid=None):
    """List only this participant's conversations under this activity's access key.

    Removing a tutor from an active class ends new questions, including in an
    imported thread that used several tutors. Direct and publication grants must
    still be current even to read. Only a detail request loads the messages.
    """
    allowed = {item["id"] for item in assigned}
    fields = ", c.chat AS chat, c.revision AS revision, c.pending_since AS pending_since" if cid is not None else ""
    clause = "AND c.id=?" if cid is not None else ""
    args = (uid, activity, str(cid)) if cid is not None else (uid, activity)
    rows = db.execute(
        f"""SELECT ac.conversation_id AS id, ac.title AS title, ac.archived AS archived,
                   c.assistant_id AS assistant_id, c.updated_at AS updated_at,
                   a.activity_type='chat' AND NOT EXISTS (
                     SELECT 1 FROM {p}chat_publications cp WHERE cp.activity_id=a.id
                   ) AS classroom, historic.assistant_id AS earlier
                   {fields}
            FROM {p}activity_conversations ac
            JOIN {p}conversations c ON c.id=ac.conversation_id
            JOIN {p}access_keys k ON k.id=c.key_id AND k.origin='activity'
            JOIN {p}lti_activities a ON a.id=k.activity_id AND a.organization_id=k.organization_id
            JOIN {p}lti_activity_users u ON u.id=ac.activity_user_id AND u.activity_id=a.id
            LEFT JOIN {p}conversation_assistants historic ON historic.conversation_id=c.id
            WHERE u.id=? AND a.id=? AND a.status='active' {clause}
            ORDER BY c.updated_at DESC, ac.conversation_id""", args)
    indexed = {}
    for row in rows:
        item = indexed.get(row["id"])
        if item is None:
            item = dict(row)
            item.pop("earlier")
            item["read_only"] = row["assistant_id"] not in allowed
            indexed[row["id"]] = item
        if row["earlier"] is not None and row["earlier"] not in allowed:
            item["read_only"] = True
    visible = []
    for item in indexed.values():
        classroom = item.pop("classroom")
        if classroom or not item["read_only"]:
            visible.append(item)
    return visible


def find_chat(db, p, cid, uid, activity, *, read_only_ok=False):
    rows = _participant_chats(db, p, uid, activity, assistants(db, p, activity), cid)
    if not rows:
        raise HTTPException(404, "Conversation unavailable")
    if rows[0]["read_only"] and not read_only_ok:
        raise HTTPException(409, "This conversation is read-only. Start a new one with an available assistant.")
    return rows[0]


class NewChat(BaseModel):
    assistant_id: int
    request_id: UUID | None = None


class EditChat(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    archived: bool | None = None


class Turn(BaseModel):
    content: str = Field(min_length=1, max_length=16000)
    revision: int = Field(ge=0)
    request_id: UUID
    attachments: list[UUID] = Field(default_factory=list, max_length=5)


def _upload_problem(status, code, message):
    """An upload refused, with a code the page turns into a sentence in the student's language."""
    return HTTPException(status, {"code": code, "message": message})


def _file_name(name) -> str:
    name = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return name[:200] or "file"


def _media(db, p, activity, assigned):
    from lamb import conversations, media_policy
    from lamb.attachment_rules import assistant_settings
    policy, sites = media_policy.activity_policy(db, p, activity)
    limit = min(policy["limit_bytes"], conversations.MAX_BYTES_PER_CONVERSATION)
    limits, pictures = assistant_settings(db, p, [a["id"] for a in assigned], limit)
    uploads = {**policy, "limit_bytes": limit,
               "assistant_limits": limits, "pictures": pictures,
               "conversation_limit_bytes": conversations.MAX_BYTES_PER_CONVERSATION,
               "text_limit": conversations.MAX_ATTACHED_TEXT}
    return uploads, sites


def _check_file_policy(db, p, activity, owned):
    """Check current policy in the write transaction, including after a long transfer."""
    if owned["archived"]:
        raise HTTPException(409, "Restore this conversation before continuing it")
    policy, _ = _media(db, p, activity, [{"id": owned["assistant_id"]}])
    if not policy["enabled"]:
        raise _upload_problem(403, "uploadsOff", "Uploads are off in this organization")
    policy["limit_bytes"] = policy["assistant_limits"].get(owned["assistant_id"], 0)
    return policy


def _check_file(policy, size, picture):
    if size > policy["limit_bytes"]:
        raise _upload_problem(413, "tooLarge", "This file is larger than the limit")
    if picture and not policy["pictures"]:
        raise _upload_problem(422, "noPictures", "This assistant does not read pictures")


def _back_claims(request, activity):
    data = auth.decode_token(request.cookies.get(COOKIE, "")) or {}
    back = data.get("back")
    return back if isinstance(back, dict) and back.get("lti_activity_id") == activity else None


@router.post("/{activity}/exit")
def leave(activity: int, request: Request):
    """The student, or the teacher, leaves the chat: the pass ends now."""
    from fastapi.responses import JSONResponse
    session(request, activity)
    response = JSONResponse({"left": True})
    _chat_cookie(response, activity)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/{activity}/dashboard")
def back_to_dashboard(activity: int, request: Request):
    """An instructor who entered the chat from the dashboard goes back to it."""
    uid = session(request, activity)
    back = _back_claims(request, activity)
    with database() as (db, p):
        teacher = db.execute(f"SELECT is_instructor FROM {p}lti_activity_users WHERE id=?", (uid,)).fetchone()
    if not back or not teacher or not teacher[0]:
        raise HTTPException(403, "Only a teacher who came from the dashboard can go back to it")
    token = auth.create_token({"lti_type": "dashboard", **back}, expires_delta=timedelta(hours=1))
    target = (f"{module_public_base()}/m/chat/dashboard?resource_link_id={quote(str(back['lti_resource_link_id']), safe='')}"
              f"&token={quote(token, safe='')}")
    response = RedirectResponse(target, status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/{activity}/history")
def history(activity: int, request: Request):
    uid = session(request, activity)
    with database() as (db, p):
        assigned = assistants(db, p, activity)
        uploads, sites = _media(db, p, activity, assigned)
        return {
            "assistants": assigned,
            "chats": _participant_chats(db, p, uid, activity, assigned),
            "dashboard": _back_claims(request, activity) is not None,
            "uploads": uploads,
            "sites": sites,
        }


@router.post("/{activity}/chats", status_code=201)
def create(activity: int, body: NewChat, request: Request):
    from lamb import conversations
    uid = session(request, activity)
    key = activity_key(activity)
    with database() as (db, p):
        db.execute("BEGIN IMMEDIATE")
        if body.assistant_id not in {a["id"] for a in assistants(db, p, activity)}:
            raise HTTPException(403, "Assistant unavailable")
        now = int(time.time())
        # A lost POST reply must not leave several empty conversations. Use a
        # stable name within this enrollment, then recheck access on every read.
        target = None
        if body.request_id is not None:
            target = uuid5(body.request_id, f"student-chat:{activity}:{uid}")
            if conversations.load(db, p, key, target):
                existing = find_chat(db, p, target, uid, activity, read_only_ok=True)
                if existing["assistant_id"] != body.assistant_id:
                    raise HTTPException(409, "That request opened a different assistant")
                return {"id": str(target)}
        cid = conversations.new(db, p, key, body.assistant_id, now, conversation_id=target)
        db.execute(
            f"""INSERT INTO {p}activity_conversations (conversation_id, activity_user_id, title, archived, created_at)
            VALUES (?,?,'',0,?)""",
            (cid, uid, now),
        )
        return {"id": cid}


@router.get("/{activity}/chats/{cid}")
def detail(activity: int, cid: UUID, request: Request):
    from lamb import conversations
    uid = session(request, activity)
    with database() as (db, p):
        r = find_chat(db, p, cid, uid, activity, read_only_ok=True)
        return {
            "id": r["id"],
            "title": r["title"],
            "assistant_id": r["assistant_id"],
            "revision": r["revision"],
            "answer_pending": bool(r["pending_since"] and
                                   conversations.NOW() - r["pending_since"] < conversations.LEASE_SECONDS),
            "archived": bool(r["archived"]),
            "read_only": r["read_only"],
            "messages": conversations.messages(r),
            "attachments": conversations.attachments(db, p, cid),
        }


@router.get("/{activity}/chats/{cid}/files/{file_id}")
def download_attachment(activity: int, cid: UUID, file_id: UUID, request: Request):
    from lamb import conversations
    uid = session(request, activity)
    with database() as (db, p):
        find_chat(db, p, cid, uid, activity, read_only_ok=True)
        row = conversations.attachment(db, p, cid, file_id)
        if not row:
            raise HTTPException(404, "Attachment unavailable")
        return Response(
            row["content"],
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(row["filename"], safe=""),
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )


# Room for the form's own lines around the file.
UPLOAD_OVERHEAD = 16 * 1024


def _upload_id(cid: UUID, request_id: UUID, revision: int) -> str:
    # Import repair reserves UUIDv5 for files from the historical conversation.
    # UUIDv8 leaves room for an application-specific, repeatable receipt. Keep
    # the standard UUID variant and leave the learner's upload in the draft.
    data = f"upload:{cid}:{request_id}:{revision}".encode("ascii")
    raw = bytearray(hashlib.sha256(data).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x80
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(UUID(bytes=bytes(raw)))


def _upload_receipt(request: Request, cid: UUID):
    """Old clients have no receipt. Reject partial ones before reading bytes."""
    raw = request.headers.get("x-lamb-upload")
    if raw is None:
        return None, None
    try:
        nonce, version = raw.split(":")
        if not version.isascii() or not version.isdigit() or len(version) > 18:
            raise ValueError
        revision = int(version)
        return _upload_id(cid, UUID(nonce), revision), revision
    except ValueError:
        raise HTTPException(422, "Invalid upload receipt") from None


def _check_revision(chat, expected):
    if expected is not None and chat["revision"] != expected:
        raise HTTPException(409, "The conversation changed")


@router.post("/{activity}/chats/{cid}/files", status_code=201)
async def upload(activity: int, cid: UUID, request: Request):
    """A file or a picture for the next message (access design of 13 December 2026, decisions 19, 26, 33).

    Switched on per organization; at most the organization's limit (2 MB unless an administrator
    changed it); a picture only for an assistant that reads pictures; a document only if its
    text can be read. The file waits with the conversation until the student sends a message."""
    from starlette.concurrency import run_in_threadpool
    from lamb import conversations
    uid = session(request, activity)
    file_id, revision = _upload_receipt(request, cid)
    with database() as (db, p):
        owned = find_chat(db, p, cid, uid, activity)
        _check_revision(owned, revision)
        policy = _check_file_policy(db, p, activity, owned)
        if (conversations.pending_attachments(db, p, cid) >= conversations.MAX_ATTACHMENTS_PER_MESSAGE
                and not (file_id and _pending_file(db, p, cid, file_id))):
            raise _upload_problem(409, "tooManyFiles", "Send the files already attached first")
    limit = policy["limit_bytes"]
    declared = request.headers.get("content-length", "")
    if not declared.isdigit():
        raise HTTPException(411, "The upload must state its length")
    if int(declared) > limit + UPLOAD_OVERHEAD:
        raise _upload_problem(413, "tooLarge", "This file is larger than the limit")
    form = await request.form(max_files=1, max_fields=1)
    try:
        sent = form.get("file")
        if sent is None or not hasattr(sent, "read"):
            raise HTTPException(422, "No file in the upload")
        data = await sent.read(limit + 1)
        name = _file_name(sent.filename)
    finally:
        await form.close()
    if len(data) > limit:
        raise _upload_problem(413, "tooLarge", "This file is larger than the limit")
    if not data:
        raise _upload_problem(415, "fileType", "The file is empty")
    kind = conversations.sniff(data, name)
    if kind is None:
        raise _upload_problem(415, "fileType", "This kind of file is not accepted")
    _check_file(policy, len(data), kind[0] == "image")
    truncated = False
    if kind[0] != "image":
        try:
            preview = await run_in_threadpool(conversations.document_preview, kind[1], data)
        except ReaderUnavailable:
            raise _upload_problem(503, "readerBusy", "The document reader is busy. Please try again.") from None
        if kind[0] == "document" and not preview[:conversations.MAX_ATTACHED_TEXT].strip():
            raise _upload_problem(422, "noText", "No text could be read from this file")
        truncated = len(preview) > conversations.MAX_ATTACHED_TEXT
    with database() as (db, p):
        db.execute("BEGIN IMMEDIATE")
        owned = find_chat(db, p, cid, uid, activity)
        _check_revision(owned, revision)
        _check_file(_check_file_policy(db, p, activity, owned), len(data), kind[0] == "image")
        if file_id:
            previous = _pending_file(db, p, cid, file_id)
            if previous:
                if (previous["message_id"] or previous["filename"] != name or previous["mime"] != kind[1]
                        or previous["digest"] != hashlib.sha256(data).hexdigest()):
                    raise HTTPException(409, "This upload receipt was already used")
                return {"id": file_id, "filename": name, "mime": kind[1], "message_id": "", "truncated": truncated}
        if conversations.pending_attachments(db, p, cid) >= conversations.MAX_ATTACHMENTS_PER_MESSAGE:
            raise _upload_problem(409, "tooManyFiles", "Send the files already attached first")
        if not conversations.room_for(db, p, cid, len(data)):
            raise _upload_problem(409, "conversationFull", "This conversation holds as many files as it can; start a new one")
        file_id = conversations.add_attachment(db, p, cid, name, kind[1], data, file_id=file_id)
    return {"id": file_id, "filename": name, "mime": kind[1], "message_id": "", "truncated": truncated}


def _pending_file(db, p, cid, file_id):
    return db.execute(
        f"""SELECT filename,mime,message_id,digest FROM {p}conversation_attachments
            WHERE conversation_id=? AND id=?""", (str(cid), file_id)
    ).fetchone()


@router.delete("/{activity}/chats/{cid}/uploads/{request_id}", status_code=204)
def discard(activity: int, cid: UUID, request_id: UUID, revision: int, request: Request):
    """Cancel an upload whose result was lost. Keep all other unsent files."""
    from lamb import conversations
    if not 0 <= revision < 10**18:
        raise HTTPException(422, "Invalid upload revision")
    uid = session(request, activity)
    file_id = _upload_id(cid, request_id, revision)
    with database() as (db, p):
        db.execute("BEGIN IMMEDIATE")
        owned = find_chat(db, p, cid, uid, activity, read_only_ok=True)
        if revision > owned["revision"]:
            raise HTTPException(409, "The conversation changed")
        row = _pending_file(db, p, cid, file_id)
        if row and row["message_id"]:
            raise _upload_problem(409, "alreadySent", "That file was already sent")
        if row:
            conversations.remove_pending(db, p, cid, file_id)
        # A still-running reader checks this revision again inside its write
        # transaction. An earlier cancellation or a turn already advanced it.
        db.execute(f"UPDATE {p}conversations SET revision=revision+1 WHERE id=? AND revision=?",
                   (str(cid), revision))
    return Response(status_code=204)


@router.delete("/{activity}/chats/{cid}/files/{file_id}", status_code=204)
def take_back(activity: int, cid: UUID, file_id: UUID, request: Request):
    """Take back a file not yet sent."""
    from lamb import conversations
    uid = session(request, activity)
    with database() as (db, p):
        find_chat(db, p, cid, uid, activity, read_only_ok=True)
        if not conversations.remove_pending(db, p, cid, file_id):
            raise HTTPException(404, "That file was already sent or is not here")
    return Response(status_code=204)


@router.patch("/{activity}/chats/{cid}")
def edit(activity: int, cid: UUID, body: EditChat, request: Request):
    uid = session(request, activity)
    with database() as (db, p):
        find_chat(db, p, cid, uid, activity, read_only_ok=True)
        db.execute(
            f"""UPDATE {p}activity_conversations SET title=COALESCE(?,title), archived=COALESCE(?,archived)
            WHERE conversation_id=? AND activity_user_id=?""",
            (body.title, body.archived, str(cid), uid),
        )
    return {"id": str(cid)}


TURNS_PER_MINUTE = 12


@router.post("/{activity}/chats/{cid}/turn")
async def turn(activity: int, cid: UUID, body: Turn, request: Request):
    """One turn. The core stores the question at once and the answer as it ends (lamb.conversations);
    the activity answers for whose conversation it is, its archive and the student's pace."""
    from lamb import conversations
    uid = session(request, activity)
    key = activity_key(activity)

    def guard(db, p, row):
        owned = find_chat(db, p, cid, uid, activity)
        if owned["archived"]:
            raise HTTPException(409, "Restore this conversation before continuing it")
        if body.attachments:
            policy = _check_file_policy(db, p, activity, owned)
            for file_id in body.attachments:
                file = db.execute(f"""SELECT length(b.content), f.mime FROM {p}conversation_attachments f
                    JOIN {p}attachment_blobs b ON b.digest=f.digest
                    WHERE f.id=? AND f.conversation_id=? AND f.message_id=''""",
                    (str(file_id), str(cid))).fetchone()
                if file:
                    _check_file(policy, file[0], file[1] in conversations.IMAGE_TYPES)
        now = int(time.time())
        recent = db.execute(
            f"SELECT COUNT(*) FROM {p}student_turns WHERE activity_user_id=? AND started_at>?",
            (uid, now - 60),
        ).fetchone()[0]
        if recent >= TURNS_PER_MINUTE:
            raise HTTPException(429, "Please wait before sending another message")
        db.execute(f"DELETE FROM {p}student_turns WHERE started_at<=?", (now - 60,))
        db.execute(f"INSERT INTO {p}student_turns VALUES (?,?)", (uid, now))
        db.execute(
            f"UPDATE {p}activity_conversations SET title=? WHERE conversation_id=? AND title=''",
            (body.content[:80], str(cid)),
        )

    with database() as (db, p):
        pictures = conversations.reads_pictures(db, p, find_chat(db, p, cid, uid, activity)["assistant_id"])
    events = await conversations.turn(LambDatabaseManager(), key, cid, body.content, body.revision,
                                      body.request_id, guard=guard, attachments=body.attachments, pictures=pictures)

    async def stream():
        async with aclosing(events):
            async for kind, value in events:
                if kind == "delta":
                    yield pack({"delta": value}) + "\n"
                elif kind == "done":
                    yield pack({"done": True}) + "\n"
                else:
                    yield pack({"error": value}) + "\n"

    return StreamingResponse(
        stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store"},
    )


def published_launch(
    username, key, subject, installation, resource, *, session_instance=None, embedded=False, locale=""
):
    if not subject or not resource:
        raise HTTPException(403, "Incomplete publication launch")
    with database() as (db, p):
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            f"""SELECT s.id,s.organization_id,s.owner,s.name FROM {p}assistant_publish pub
            JOIN {p}assistants s ON s.id=pub.assistant_id WHERE pub.oauth_consumer_name=?""",
            (key,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Publication unavailable")
        from lamb.native_chat import publication_activity

        aid = publication_activity(db, p, row, key, installation, resource, create=True)
    return launch(
        {"id": aid},
        username,
        username,
        subject,
        lms_instance=session_instance or installation,
        locale=locale,
        embedded=embedded,
    )
