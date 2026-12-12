"""Student-only native chat. A verified LTI launch sets a scoped HttpOnly cookie."""

from contextlib import closing, contextmanager
from datetime import timedelta
import hashlib
import json
import sqlite3
import time
from uuid import UUID, uuid4
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, StreamingResponse, Response
from pydantic import BaseModel, Field
from lamb import auth
from lamb.database_manager import LambDatabaseManager
from lamb.modules.base import module_public_base
from lamb.native_chat import pack, selected_messages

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
    if not subject:
        raise HTTPException(403, "The LMS must supply a participant identifier")
    now = int(time.time())
    with database() as (db, p):
        db.execute("BEGIN IMMEDIATE")
        records = db.execute(
            f"SELECT id FROM {p}lti_activity_users WHERE activity_id=? AND lms_user_id=?",
            (activity["id"], subject),
        ).fetchall()
        if len(records) > 1:
            raise HTTPException(409, "Activity enrollment needs reconciliation")
        if records:
            uid = records[0]["id"]
            db.execute(
                f"UPDATE {p}lti_activity_users SET last_access_at=?, is_instructor=?, access_count=access_count+1 WHERE id=?",
                (now, int(instructor), uid),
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
                username,
                display,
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
):
    uid = enrollment(activity, lms_user_id, username, display_name, is_instructor)
    aid = activity["id"]
    if accepted:
        with database() as (db, p):
            db.execute(
                f"UPDATE {p}lti_activity_users SET consent_given_at=COALESCE(consent_given_at,?) WHERE id=? AND activity_id=?",
                (int(time.time()), uid, aid),
            )
    response = RedirectResponse(
        f"{module_public_base()}/m/chat/student?activity={aid}", status_code=303
    )
    set_session_cookie(response, aid, uid, lms_instance)
    return response


def set_session_cookie(response, aid, uid, lms_instance=""):
    token = auth.create_token(
        {
            "scope": "activity_chat",
            "type": "native_student_chat",
            "activity": aid,
            "participant": uid,
            "lms_instance": lms_instance,
        },
        expires_delta=timedelta(hours=2),
    )
    secure = module_public_base().startswith("https://")
    response.set_cookie(
        COOKIE,
        token,
        path=f"{PREFIX}/{aid}/",
        httponly=True,
        secure=secure,
        samesite="none" if secure else "lax",
        max_age=7200,
    )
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
    uid = data["participant"]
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
    return [
        dict(row)
        for row in db.execute(
            f"""SELECT s.id AS id,s.name AS name FROM {p}lti_activity_assistants b
        JOIN {p}assistants s ON s.id=b.assistant_id JOIN {p}lti_activities a ON a.id=b.activity_id
        WHERE b.activity_id=? AND s.organization_id=a.organization_id AND s.owner!='deleted_assistant@owi.com'
        UNION
        SELECT s.id AS id,s.name AS name FROM {p}direct_chat_activities d
        JOIN {p}Creator_users cu ON cu.id=d.account_id
        JOIN {p}assistants s ON s.organization_id=cu.organization_id
        JOIN {p}assistant_publish pub ON pub.assistant_id=s.id
        WHERE d.activity_id=? AND cu.enabled=1 AND (s.owner=cu.user_email OR EXISTS
            (SELECT 1 FROM {p}assistant_chat_grants g WHERE g.account_id=cu.id AND g.assistant_id=s.id))
        ORDER BY name,id""",
            (activity, activity),
        )
    ]


def find_chat(db, p, cid, uid, activity):
    row = db.execute(
        f"SELECT * FROM {p}student_chats WHERE id=? AND activity_user_id=?",
        (str(cid), uid),
    ).fetchone()
    allowed = {item["id"] for item in assistants(db, p, activity)}
    required = {
        item[0]
        for item in db.execute(
            f"SELECT assistant_id FROM {p}student_chat_assistants WHERE chat_id=?",
            (str(cid),),
        )
    }
    if not row or row["assistant_id"] not in allowed or not required.issubset(allowed):
        raise HTTPException(404, "Conversation unavailable")
    return row


class NewChat(BaseModel):
    assistant_id: int


class EditChat(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    archived: bool | None = None


class Turn(BaseModel):
    content: str = Field(min_length=1, max_length=16000)
    revision: int = Field(ge=0)
    request_id: UUID


@router.get("/{activity}/history")
def history(activity: int, request: Request):
    uid = session(request, activity)
    with database() as (db, p):
        rows = db.execute(
            f"""SELECT id,title,archived,assistant_id,updated_at FROM {p}student_chats
            WHERE activity_user_id=? AND NOT EXISTS (
                SELECT 1 FROM {p}student_chat_assistants historic
                WHERE historic.chat_id={p}student_chats.id AND NOT EXISTS (
                    SELECT 1 FROM {p}lti_activity_assistants bound JOIN {p}lti_activities activity ON activity.id=bound.activity_id
                    JOIN {p}assistants assistant ON assistant.id=bound.assistant_id AND assistant.organization_id=activity.organization_id
                    WHERE bound.activity_id=? AND bound.assistant_id=historic.assistant_id))
                ORDER BY updated_at DESC,id""",
            (uid, activity),
        )
        assigned = assistants(db, p, activity)
        allowed = {item["id"] for item in assigned}
        return {
            "assistants": assigned,
            "chats": [dict(r) for r in rows if r["assistant_id"] in allowed],
        }


@router.post("/{activity}/chats", status_code=201)
def create(activity: int, body: NewChat, request: Request):
    uid = session(request, activity)
    with database() as (db, p):
        db.execute("BEGIN IMMEDIATE")
        if body.assistant_id not in {a["id"] for a in assistants(db, p, activity)}:
            raise HTTPException(403, "Assistant unavailable")
        cid = str(uuid4())
        now = int(time.time())
        db.execute(
            f"""INSERT INTO {p}student_chats(id,activity_user_id,assistant_id,title,chat,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?)""",
            (
                cid,
                uid,
                body.assistant_id,
                "",
                pack(
                    {
                        "models": [f"lamb_assistant.{body.assistant_id}"],
                        "history": {"messages": {}, "currentId": None},
                    }
                ),
                now,
                now,
            ),
        )
        return {"id": cid}


@router.get("/{activity}/chats/{cid}")
def detail(activity: int, cid: UUID, request: Request):
    uid = session(request, activity)
    with database() as (db, p):
        r = find_chat(db, p, cid, uid, activity)
        files = [
            dict(item)
            for item in db.execute(
                f"""SELECT id,message_id,filename,mime
            FROM {p}student_chat_attachments WHERE chat_id=? ORDER BY rowid""",
                (str(cid),),
            )
        ]
        messages = []
        for message in selected_messages(json.loads(r["chat"])):
            if message["role"] not in {"user", "assistant"}:
                continue
            content = message.get("content", "")
            if isinstance(content, list):
                content = "\n".join(
                    part["text"]
                    for part in content
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
            messages.append(
                {"id": message["id"], "role": message["role"], "content": content}
            )
        return {
            "id": r["id"],
            "title": r["title"],
            "assistant_id": r["assistant_id"],
            "revision": r["revision"],
            "archived": bool(r["archived"]),
            "messages": messages,
            "attachments": files,
        }


@router.get("/{activity}/chats/{cid}/files/{file_id}")
def download_attachment(activity: int, cid: UUID, file_id: UUID, request: Request):
    uid = session(request, activity)
    with database() as (db, p):
        find_chat(db, p, cid, uid, activity)
        row = db.execute(
            f"""SELECT f.filename,b.content FROM {p}student_chat_attachments f
            JOIN {p}student_attachment_blobs b ON b.digest=f.digest
            WHERE f.id=? AND f.chat_id=?""",
            (str(file_id), str(cid)),
        ).fetchone()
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


@router.patch("/{activity}/chats/{cid}")
def edit(activity: int, cid: UUID, body: EditChat, request: Request):
    uid = session(request, activity)
    with database() as (db, p):
        find_chat(db, p, cid, uid, activity)
        db.execute(
            f"""UPDATE {p}student_chats SET title=COALESCE(?,title),archived=COALESCE(?,archived)
            WHERE id=? AND activity_user_id=?""",
            (body.title, body.archived, str(cid), uid),
        )
    return {"id": str(cid)}


def append_message(chat, key, role, content):
    history = chat["history"]
    parent = history["currentId"]
    history["messages"][key] = {
        "id": key,
        "role": role,
        "content": content,
        "parentId": parent,
        "childrenIds": [],
        "timestamp": int(time.time()),
    }
    if parent:
        history["messages"][parent].setdefault("childrenIds", []).append(key)
    history["currentId"] = key


@router.post("/{activity}/chats/{cid}/turn")
async def turn(activity: int, cid: UUID, body: Turn, request: Request):
    from lamb.completions.main import run_lamb_assistant
    from lamb.completions.conversation_state import Conversation

    uid = session(request, activity)
    key = str(body.request_id)
    lease = str(uuid4())
    now = int(time.time())
    with database() as (db, p):
        db.execute("BEGIN IMMEDIATE")
        row = find_chat(db, p, cid, uid, activity)
        aid = row["assistant_id"]
        chat = json.loads(row["chat"])
        chain = selected_messages(chat)
        if key in chat["history"]["messages"] or row["revision"] != body.revision:
            raise HTTPException(409, "Reload this conversation before sending again")
        if row["pending_since"] and now - row["pending_since"] < 300:
            raise HTTPException(409, "An answer is in progress")
        if len(chat["history"]["messages"]) >= 1000:
            raise HTTPException(422, "Start a new conversation")
        recent = db.execute(
            f"SELECT COUNT(*) FROM {p}student_turns WHERE activity_user_id=? AND started_at>?",
            (uid, now - 60),
        ).fetchone()[0]
        if recent >= 12:
            raise HTTPException(429, "Please wait before sending another message")
        db.execute(f"DELETE FROM {p}student_turns WHERE started_at<=?", (now - 60,))
        db.execute(f"INSERT INTO {p}student_turns VALUES (?,?)", (uid, now))
        db.execute(
            f"UPDATE {p}student_chats SET pending_key=?,pending_since=? WHERE id=?",
            (lease, now, str(cid)),
        )
    messages = [
        {"role": m["role"], "content": m.get("content", "")}
        for m in chain
        if m["role"] in {"user", "assistant"}
    ]
    messages.append({"role": "user", "content": body.content})

    def finish(answer):
        with database() as (db, p):
            db.execute("BEGIN IMMEDIATE")
            if answer is not None:
                append_message(chat, key, "user", body.content)
                append_message(chat, str(uuid4()), "assistant", answer)
                db.execute(
                    f"""UPDATE {p}student_chats SET chat=?,revision=revision+1,updated_at=?,
                    title=CASE WHEN title='' THEN ? ELSE title END WHERE id=? AND pending_key=?""",
                    (pack(chat), int(time.time()), body.content[:80], str(cid), lease),
                )
            db.execute(
                f"UPDATE {p}student_chats SET pending_key=NULL,pending_since=NULL WHERE id=? AND pending_key=?",
                (str(cid), lease),
            )

    try:
        answer = await run_lamb_assistant(
            {"messages": messages, "stream": True},
            aid,
            conversation=Conversation("student", str(cid), str(uid)),
        )
        if not isinstance(answer, StreamingResponse) or answer.status_code != 200:
            raise HTTPException(502, "The assistant could not answer")
    except BaseException:
        finish(None)
        raise

    async def stream():
        pieces = []
        completed = False
        pending = ""
        try:
            async for chunk in answer.body_iterator:
                pending += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
                while "\n" in pending:
                    line, pending = pending.split("\n", 1)
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        completed = True
                        continue
                    data = json.loads(payload)
                    if data.get("error"):
                        raise RuntimeError("The assistant returned an error")
                    choices = data.get("choices") or []
                    if choices:
                        if choices[0].get("finish_reason") is not None:
                            completed = True
                        value = choices[0].get("delta", {}).get("content")
                        if isinstance(value, str):
                            pieces.append(value)
                            yield pack({"delta": value}) + "\n"
            if not pieces or not completed:
                raise RuntimeError("Incomplete assistant response")
            finish("".join(pieces))
            yield pack({"done": True}) + "\n"
        except (RuntimeError, ValueError, UnicodeError):
            yield pack({"error": "interrupted"}) + "\n"
        finally:
            finish(None)

    return StreamingResponse(
        stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store"},
    )


def published_launch(
    username, key, subject, installation, resource, *, session_instance=None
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
    )
