"""What was said: one store, under key and conversation id, with no person.

The core keeps the
messages of every conversation, its starting prompt and its attachments, under the key the
conversation belongs to. It holds no person. The application that serves people keeps its
own index of whose conversation is whose: the student chat in ``activity_conversations``,
an outside application in its own store. The core answers only to the key a conversation
belongs to; the application answers for its participants.

The question is pending while the model answers. Stopping a reply retains the question
and marks any partial answer as interrupted. A rejected request or provider failure
restores the draft and unsent files, keeping the failed exchange out of subsequent prompts.
"""
import base64
import hashlib
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from contextlib import aclosing, closing
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException

from lamb import figure_links
from lamb.completions.provider_error import ProviderFailure
from lamb.attachment_text import ReaderUnavailable
from lamb.completions.stream_text import ErrorEvent, ReplyText

from lamb.native_chat import (historical_file_id, message_text, normalize_file_parts, pack,
                              selected_line, selected_messages, shown_figures, validate_prefix)

logger = logging.getLogger(__name__)
LEASE_SECONDS = 300
MAX_MESSAGES = 1000
NOW = lambda: int(time.time())          # noqa: E731


# ---------------------------------------------------------------------------------------- schema

def _exists(cursor, name, kind="table"):
    return cursor.execute("SELECT 1 FROM sqlite_master WHERE type=? AND name=?", (kind, name)).fetchone() is not None


def migrate(cursor, p):
    """The core store and the activity's index; the student conversations of 0.9's first form move in."""
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}conversations (
        id TEXT PRIMARY KEY NOT NULL,
        key_id INTEGER NOT NULL REFERENCES {p}access_keys(id),
        assistant_id INTEGER NOT NULL REFERENCES {p}assistants(id),
        chat TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        revision INTEGER NOT NULL DEFAULT 0,
        pending_key TEXT,
        pending_since INTEGER)""")
    cursor.execute(f"CREATE INDEX IF NOT EXISTS {p}conversations_key ON {p}conversations(key_id, updated_at)")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}conversation_assistants (
        conversation_id TEXT NOT NULL REFERENCES {p}conversations(id) ON DELETE CASCADE,
        assistant_id INTEGER NOT NULL REFERENCES {p}assistants(id),
        PRIMARY KEY (conversation_id, assistant_id))""")
    # Same columns as the Creator's prompt_filter_states; owner is the key's id.
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}conversation_prompts (
        chat_id TEXT NOT NULL REFERENCES {p}conversations(id) ON DELETE CASCADE,
        assistant_id INTEGER NOT NULL, owner TEXT NOT NULL, organization_id INTEGER NOT NULL,
        system_prompt TEXT NOT NULL, definition TEXT NOT NULL, PRIMARY KEY (chat_id, assistant_id))""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}attachment_blobs (
        digest TEXT PRIMARY KEY, content BLOB NOT NULL)""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}conversation_attachments (
        id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES {p}conversations(id),
        message_id TEXT NOT NULL, filename TEXT NOT NULL, mime TEXT NOT NULL,
        digest TEXT NOT NULL REFERENCES {p}attachment_blobs(digest))""")
    cursor.execute(f"""CREATE INDEX IF NOT EXISTS {p}conversation_attachments_message
        ON {p}conversation_attachments(conversation_id, message_id)""")
    # The student chat's index: whose conversation is whose, its title, whether it is archived.
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}activity_conversations (
        conversation_id TEXT PRIMARY KEY NOT NULL REFERENCES {p}conversations(id),
        activity_user_id INTEGER NOT NULL REFERENCES {p}lti_activity_users(id),
        title TEXT NOT NULL DEFAULT '',
        archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0,1)),
        created_at INTEGER NOT NULL)""")
    cursor.execute(f"""CREATE INDEX IF NOT EXISTS {p}activity_conversations_history
        ON {p}activity_conversations(activity_user_id, archived)""")
    # A database too partial to have activities (some tests build such ones) has nothing to move or report.
    if not all(_exists(cursor, f"{p}{t}") for t in ("lti_activity_users", "lti_activities")):
        return
    adjustments = None
    if _exists(cursor, f"{p}student_chats"):
        adjustments = _move_first_form(cursor, p)
    cursor.execute(f"DROP VIEW IF EXISTS {p}activity_chat_reports")
    cursor.execute(f"""CREATE VIEW {p}activity_chat_reports AS
        SELECT c.id, ac.title, c.chat, c.created_at, c.updated_at, refs.assistant_id,
               u.id AS user_id, u.activity_id,
               CASE WHEN a.identify_chat_originator=1 THEN u.user_display_name END AS display_name
        FROM {p}conversations c JOIN {p}activity_conversations ac ON ac.conversation_id = c.id
        JOIN (SELECT id AS chat_id, assistant_id FROM {p}conversations
              UNION SELECT conversation_id, assistant_id FROM {p}conversation_assistants) refs ON refs.chat_id = c.id
        JOIN {p}lti_activity_users u ON u.id = ac.activity_user_id
        JOIN {p}lti_activities a ON a.id = u.activity_id""")
    return adjustments


def _move_first_form(cursor, p):
    """0.9's first form kept each student conversation with its participant; split it."""
    adjustments = None
    if cursor.execute(f"SELECT COUNT(*) FROM {p}student_chats").fetchone()[0]:
        _copy_first_form(cursor, p)
        adjustments = align_imports(cursor, p, first_form=True)
    _retire_first_form(cursor, p)
    return adjustments


def _copy_first_form(cursor, p):
    now = NOW()
    named = any(r[1] == "activity_name" for r in cursor.execute(f"PRAGMA table_info({p}lti_activities)"))
    label = "substr(COALESCE(a.activity_name, ''), 1, 100)" if named else "''"
    cursor.execute(f"""INSERT OR IGNORE INTO {p}access_keys (origin, label, organization_id, activity_id, created_at)
        SELECT 'activity', {label}, a.organization_id, a.id, ?
        FROM {p}lti_activities a WHERE a.id IN (
            SELECT u.activity_id FROM {p}student_chats c JOIN {p}lti_activity_users u ON u.id = c.activity_user_id)""", (now,))
    keyed = (f"FROM {p}student_chats c JOIN {p}lti_activity_users u ON u.id = c.activity_user_id "
             f"JOIN {p}access_keys k ON k.activity_id = u.activity_id AND k.origin = 'activity'")
    cursor.execute(f"""INSERT OR IGNORE INTO {p}conversations
        (id, key_id, assistant_id, chat, created_at, updated_at, revision)
        SELECT c.id, k.id, c.assistant_id, c.chat, c.created_at, c.updated_at, c.revision {keyed}""")
    cursor.execute(f"""INSERT OR IGNORE INTO {p}activity_conversations (conversation_id, activity_user_id, title, archived, created_at)
        SELECT c.id, c.activity_user_id, c.title, c.archived, c.created_at FROM {p}student_chats c""")
    if _exists(cursor, f"{p}student_chat_assistants"):
        cursor.execute(f"""INSERT OR IGNORE INTO {p}conversation_assistants
            SELECT chat_id, assistant_id FROM {p}student_chat_assistants""")
    if _exists(cursor, f"{p}student_prompt_filter_states"):
        cursor.execute(f"""INSERT OR IGNORE INTO {p}conversation_prompts
            SELECT s.chat_id, s.assistant_id, CAST(k.id AS TEXT), s.organization_id, s.system_prompt, s.definition
            FROM {p}student_prompt_filter_states s JOIN {p}student_chats c ON c.id = s.chat_id
            JOIN {p}lti_activity_users u ON u.id = c.activity_user_id
            JOIN {p}access_keys k ON k.activity_id = u.activity_id AND k.origin = 'activity'""")
    if _exists(cursor, f"{p}student_attachment_blobs"):
        cursor.execute(f"INSERT OR IGNORE INTO {p}attachment_blobs SELECT digest, content FROM {p}student_attachment_blobs")
    if _exists(cursor, f"{p}student_chat_attachments"):
        cursor.execute(f"""INSERT OR IGNORE INTO {p}conversation_attachments
            SELECT id, chat_id, message_id, filename, mime, digest FROM {p}student_chat_attachments""")
    moved = cursor.execute(f"SELECT COUNT(*) FROM {p}student_chats").fetchone()[0]
    kept = cursor.execute(f"""SELECT COUNT(*) FROM {p}student_chats c
        WHERE EXISTS (SELECT 1 FROM {p}conversations v WHERE v.id = c.id)
          AND EXISTS (SELECT 1 FROM {p}activity_conversations i WHERE i.conversation_id = c.id)""").fetchone()[0]
    if kept != moved:
        raise RuntimeError(f"{moved - kept} student conversations could not be moved to the one store; nothing was changed")


def align_imports(cursor, prefix, *, first_form=False):
    """Align the first native import and existing one-store receipts with a direct import.

    Work from the live chain, never from a fresh copy of the old source. A conversation
    may have been continued since import. Leave the revision, prompts, access key, audit
    receipt and actual pending uploads untouched. This runs inside the schema transaction.
    """
    p = validate_prefix(prefix)
    source = "student_chats" if first_form else "chat_imports"
    key = "id" if first_form else "native_id"
    if not _exists(cursor, p + source) or not _exists(cursor, p + "conversations"):
        return
    totals = dict(conversations=0, omitted_messages=0, omitted_files=0, duplicate_files=0,
                  files_kept_with_chat=0, blobs_released=0)
    # Page by immutable rowid. Do not fetch an installation's worth of graphs into memory.
    last = -1
    while True:
        rows = cursor.execute(f"""SELECT c.rowid,c.id,c.chat FROM {p}conversations c
            JOIN {p}{source} s ON s.{key}=c.id WHERE c.rowid>? ORDER BY c.rowid LIMIT 20""",
            (last,)).fetchall()
        if not rows:
            return totals if any(totals.values()) else None
        for last, cid, raw in rows:
            graph = json.loads(raw)
            line, omitted = selected_line(graph)
            omitted = set(omitted)
            files = cursor.execute(f"""SELECT id,message_id,digest FROM {p}conversation_attachments
                WHERE conversation_id=? ORDER BY rowid""", (cid,)).fetchall()
            # Source files have UUIDv5 refs. Later uploads use UUIDv4 or
            # UUIDv8 with a retry receipt. Never reclassify a student's draft.
            mirrors = normalize_file_parts(line, (f for f in files if _import_reference(f[0])))
            totals["omitted_messages"] += len(omitted)
            if graph != line or mirrors or any(mid == "" and _import_reference(fid) for fid, mid, _ in files):
                totals["conversations"] += 1
            if graph != line:
                cursor.execute(f"UPDATE {p}conversations SET chat=? WHERE id=?", (pack(line), cid))
            for file_id, mid, digest in files:
                if mid in omitted or file_id in mirrors:
                    cursor.execute(f"DELETE FROM {p}conversation_attachments WHERE id=?", (file_id,))
                    totals["omitted_files" if mid in omitted else "duplicate_files"] += 1
                    totals["blobs_released"] += release_blob(cursor, p, digest)
                elif mid == "" and _import_reference(file_id):
                    totals["files_kept_with_chat"] += 1
                    cursor.execute(f"UPDATE {p}conversation_attachments SET message_id=? WHERE id=?",
                                   (historical_file_id(line), file_id))


def _import_reference(file_id):
    try:
        return UUID(file_id).version == 5
    except (TypeError, ValueError, AttributeError):
        return False


def release_blob(c, p, digest):
    """An attachment may still be in use by another message or a different conversation."""
    removed = c.execute(f"""DELETE FROM {p}attachment_blobs WHERE digest=?
        AND NOT EXISTS (SELECT 1 FROM {p}conversation_attachments WHERE digest=?)""", (digest, digest))
    if removed.rowcount:
        with _TEXT_LOCK:
            _TEXT_CACHE.pop(digest, None)
    return int(removed.rowcount > 0)


def _retire_first_form(cursor, p):
    if _exists(cursor, f"{p}chat_imports"):
        # Its receipts pointed at student_chats; the same ids now name core conversations.
        cursor.execute(f"""CREATE TABLE {p}chat_imports_moved (
            source_id TEXT NOT NULL, source_chat_id TEXT NOT NULL, digest TEXT NOT NULL,
            native_id TEXT NOT NULL UNIQUE REFERENCES {p}conversations(id),
            PRIMARY KEY (source_id, source_chat_id))""")
        cursor.execute(f"INSERT INTO {p}chat_imports_moved SELECT source_id, source_chat_id, digest, native_id FROM {p}chat_imports")
        cursor.execute(f"DROP TABLE {p}chat_imports")
        cursor.execute(f"ALTER TABLE {p}chat_imports_moved RENAME TO {p}chat_imports")
    cursor.execute(f"DROP VIEW IF EXISTS {p}activity_chat_reports")
    for table in ("student_chat_attachments", "student_chat_assistants", "student_prompt_filter_states",
                  "student_chats", "student_attachment_blobs"):
        cursor.execute(f"DROP TABLE IF EXISTS {p}{table}")


# --------------------------------------------------------------------------------- reading

def new(c, p, key, assistant_id, now=None, *, conversation_id=None) -> str:
    """A new conversation under the key, inside the caller's transaction. The caller checks
    that the key opens the assistant."""
    cid = str(conversation_id or uuid4())
    now = now or NOW()
    c.execute(f"""INSERT INTO {p}conversations (id, key_id, assistant_id, chat, created_at, updated_at)
        VALUES (?,?,?,?,?,?)""",
              (cid, key.id, int(assistant_id),
               pack({"models": [f"lamb_assistant.{int(assistant_id)}"], "history": {"messages": {}, "currentId": None}}),
               now, now))
    return cid


def load(c, p, key, conversation_id):
    """The conversation, if it belongs to this key. Anything else is not found."""
    return c.execute(f"SELECT * FROM {p}conversations WHERE id=? AND key_id=?", (str(conversation_id), key.id)).fetchone()


def assistants_of(c, p, conversation_id) -> set:
    """Every assistant a conversation has used: its own and, for an imported one, earlier ones."""
    own = c.execute(f"SELECT assistant_id FROM {p}conversations WHERE id=?", (str(conversation_id),)).fetchone()
    older = {r[0] for r in c.execute(f"SELECT assistant_id FROM {p}conversation_assistants WHERE conversation_id=?",
                                     (str(conversation_id),))}
    return ({own[0]} if own else set()) | older


def messages(row, figures=False) -> list:
    """The line of messages the conversation stands on, as a reader sees it. ``figures`` leaves the links to
    them in the text, for a reader that opens them through ``native_chat.figure``."""
    result = []
    for message in selected_messages(json.loads(row["chat"])):
        if message["role"] not in {"user", "assistant"}:
            continue
        content = message_text(message.get("content"))
        entry = {"id": message["id"], "role": message["role"], "content": content,
                 **(shown_figures(message) if figures else {})}
        if message.get("interrupted"):
            entry["interrupted"] = True
        result.append(entry)
    return result


def attachments(c, p, conversation_id) -> list:
    return [dict(id=r[0], message_id=r[1], filename=r[2], mime=r[3]) for r in c.execute(
        f"SELECT id, message_id, filename, mime FROM {p}conversation_attachments WHERE conversation_id=? ORDER BY rowid",
        (str(conversation_id),))]


def attachment(c, p, conversation_id, file_id):
    return c.execute(f"""SELECT f.filename, b.content FROM {p}conversation_attachments f
        JOIN {p}attachment_blobs b ON b.digest = f.digest WHERE f.id=? AND f.conversation_id=?""",
                     (str(file_id), str(conversation_id))).fetchone()


# ------------------------------------------------------------------------------ attachments

MAX_ATTACHMENTS_PER_MESSAGE = 5
# Every turn sends the conversation's files again, so a conversation holds a bounded amount of them.
MAX_FILES_PER_CONVERSATION = 20
MAX_BYTES_PER_CONVERSATION = 25 * 1024 * 1024
MAX_ATTACHED_TEXT = 100_000
TEXT_TYPES = {".txt": "text/plain", ".md": "text/markdown", ".csv": "text/csv", ".json": "text/plain"}
PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
_TEXT_CACHE = OrderedDict()          # digest -> text of the documents read last
_TEXT_LOCK = threading.Lock()


def sniff(data: bytes, filename: str):
    """What an uploaded file is, from its bytes: ("image", mime), ("text", mime), ("document", mime) or None.

    Pictures by their signature; text by extension and valid UTF-8; PDF and Word by signature
    and extension. Anything else is refused."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image", "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image", "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image", "image/webp"
    extension = os.path.splitext((filename or "").lower())[1]
    if extension == ".pdf" and data.startswith(b"%PDF-"):
        return "document", PDF
    if extension == ".docx" and data.startswith(b"PK\x03\x04"):
        return "document", DOCX
    if extension in TEXT_TYPES:
        try:
            text = data.decode("utf-8")
            if "\x00" in text:
                return None
            if extension == ".json":
                json.loads(text)
        except (ValueError, RecursionError):
            return None
        return "text", TEXT_TYPES[extension]
    return None


def document_text(mime, content, digest=None) -> str:
    """The text of an attached document, as far as it can be read ('' for anything else)."""
    if digest:
        with _TEXT_LOCK:
            if digest in _TEXT_CACHE:
                _TEXT_CACHE.move_to_end(digest)
                return _TEXT_CACHE[digest]
    text = document_preview(mime, content)[:MAX_ATTACHED_TEXT]
    if digest and text.strip():
        with _TEXT_LOCK:
            _TEXT_CACHE[digest] = text
            while len(_TEXT_CACHE) > 64:
                _TEXT_CACHE.popitem(last=False)
    return text


def document_preview(mime, content):
    """One extra character tells the uploader when only part of the text will be used."""
    if mime.startswith("text/"):
        text = content.decode("utf-8", "replace")
    elif mime in (PDF, DOCX):
        from lamb.attachment_text import extract
        text = extract("pdf" if mime == PDF else "docx", content, MAX_ATTACHED_TEXT + 1)
    else:
        text = ""
    return text[:MAX_ATTACHED_TEXT + 1]


def upload_id(cid: UUID, request_id: UUID, revision: int) -> str:
    # Import repair reserves UUIDv5 for files from the historical conversation.
    # UUIDv8 leaves room for an application-specific, repeatable receipt. Keep
    # the standard UUID variant and leave the learner's upload in the draft.
    data = f"upload:{cid}:{request_id}:{revision}".encode("ascii")
    raw = bytearray(hashlib.sha256(data).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x80
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(UUID(bytes=bytes(raw)))


def add_attachment(c, p, conversation_id, filename, mime, content, *, file_id=None) -> str:
    """Keep an uploaded file with the conversation, not yet sent (no message)."""
    digest = hashlib.sha256(content).hexdigest()
    c.execute(f"INSERT OR IGNORE INTO {p}attachment_blobs VALUES (?,?)", (digest, content))
    file_id = str(file_id or uuid4())
    c.execute(f"INSERT INTO {p}conversation_attachments VALUES (?,?,?,?,?,?)",
              (file_id, str(conversation_id), "", filename, mime, digest))
    return file_id


def room_for(c, p, conversation_id, size) -> bool:
    """Whether the conversation can take one more file of this size."""
    count, total = c.execute(f"""SELECT COUNT(*), COALESCE(SUM(LENGTH(b.content)), 0) FROM {p}conversation_attachments f
        JOIN {p}attachment_blobs b ON b.digest=f.digest WHERE f.conversation_id=?""", (str(conversation_id),)).fetchone()
    return count < MAX_FILES_PER_CONVERSATION and total + size <= MAX_BYTES_PER_CONVERSATION


def pending_attachments(c, p, conversation_id) -> int:
    return c.execute(f"SELECT COUNT(*) FROM {p}conversation_attachments WHERE conversation_id=? AND message_id=''",
                     (str(conversation_id),)).fetchone()[0]


def remove_pending(c, p, conversation_id, file_id) -> bool:
    """Take back a file not yet sent. A file sent with a message stays with it."""
    row = c.execute(f"""DELETE FROM {p}conversation_attachments
        WHERE id=? AND conversation_id=? AND message_id='' RETURNING digest""",
        (str(file_id), str(conversation_id))).fetchone()
    if not row:
        return False
    release_blob(c, p, row[0])
    return True


def reads_pictures(c, p, assistant_id) -> bool:
    """Whether the assistant was set to read pictures (its 'vision' capability)."""
    row = c.execute(f"SELECT api_callback FROM {p}assistants WHERE id=?", (assistant_id,)).fetchone()
    try:
        return vision_enabled(json.loads(row[0] or "{}")) if row else False
    except (TypeError, ValueError):
        return False


def vision_enabled(metadata) -> bool:
    flags = metadata.get("capabilities") if isinstance(metadata, dict) else None
    return isinstance(flags, dict) and bool(flags.get("vision", False))


def _files_by_message(c, p, conversation_id) -> dict:
    files = {}
    for message_id, filename, mime, content, digest in c.execute(
            f"""SELECT f.message_id, f.filename, f.mime, b.content, b.digest FROM {p}conversation_attachments f
            JOIN {p}attachment_blobs b ON b.digest = f.digest WHERE f.conversation_id=? AND f.message_id != ''
            ORDER BY f.rowid""", (str(conversation_id),)):
        files.setdefault(message_id, []).append((filename, mime, content, digest))
    return files


def model_messages(content, files, pictures=True) -> list:
    """A message with its files, as the assistant receives it. A message without files passes as
    it came, multimodal parts included (an outside application may send pictures itself).

    Documents travel in a message of their own just before the question, so the assistant's
    prompt template and its knowledge-base search use the question alone. Pictures travel with
    the question, to an assistant that reads pictures; to any other, by name only."""
    if not files:
        return [{"role": "user", "content": content}]
    parts = ([dict(part) for part in content if isinstance(part, dict)] if isinstance(content, list)
             else [{"type": "text", "text": content or ""}])
    documents, notes, images = [], [], []
    for filename, mime, data, digest in files:
        if mime in IMAGE_TYPES:
            if pictures:
                images.append({"type": "image_url",
                               "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}})
            else:
                notes.append(f"[Attached picture: {filename}]")
        else:
            read = document_text(mime, data, digest)
            documents.append(f"[Attached file: {filename}]\n{read}" if read else f"[Attached file: {filename}]")
    if notes:
        parts.append({"type": "text", "text": "\n\n".join(notes)})
    result = [{"role": "user", "content": "\n\n".join(documents)}] if documents else []
    if images or isinstance(content, list):
        result.append({"role": "user", "content": parts + images})
    else:
        result.append({"role": "user", "content": "\n\n".join(part["text"] for part in parts if part.get("type") == "text")})
    return result


# ----------------------------------------------------------------------------------- a turn

def _append(chat, key, role, content, **extra):
    history = chat["history"]
    parent = history["currentId"]
    history["messages"][key] = {"id": key, "role": role, "content": content, "parentId": parent,
                                "childrenIds": [], "timestamp": NOW(), **extra}
    if parent:
        history["messages"][parent].setdefault("childrenIds", []).append(key)
    history["currentId"] = key


@dataclass
class TurnReceipt:
    """Optional outcome for API clients. Never contains the prompt or partial answer."""
    failure: ProviderFailure | None = None
    usage: dict | None = None


async def turn(db, key, conversation_id, content, revision, request_id, *, guard=None, attachments=(),
               pictures=True, receipt=None, show_figures=False):
    """Store the question, ask the model, store the answer. Returns an async iterator of events:
    ("delta", text) while the answer arrives, then ("done", None) or ("error", "interrupted").

    ``guard(c, p, row)`` runs inside the same transaction as the checks, for the application's
    own conditions (whose conversation, archived, rate). A student stop preserves the
    partial answer. Explicit provider failures restore the previous conversation.
    """
    import sqlite3
    from lamb.completions.conversation_state import Conversation
    from lamb.completions.main import run_lamb_assistant
    from lamb.completions.image_input import REFUSALS, ModelRefusal, RequestTooLong

    request_id = str(request_id)
    lease = str(uuid4())
    p = db.table_prefix
    with closing(db.get_connection()) as c:
        c.row_factory = sqlite3.Row
        with c:
            c.execute("BEGIN IMMEDIATE")
            row = load(c, p, key, conversation_id)
            if not row:
                raise HTTPException(404, "Conversation unavailable")
            if guard is not None:
                guard(c, p, row)
            chat = json.loads(row["chat"])
            if request_id in chat["history"]["messages"] or row["revision"] != revision:
                raise HTTPException(409, "Reload this conversation before sending again")
            if row["pending_since"] and NOW() - row["pending_since"] < LEASE_SECONDS:
                raise HTTPException(409, "An answer is in progress")
            if len(chat["history"]["messages"]) >= MAX_MESSAGES:
                raise HTTPException(422, "Start a new conversation")
            line = [m for m in selected_messages(chat) if m["role"] in {"user", "assistant"}]
            files = [str(a) for a in attachments]
            if len(files) > MAX_ATTACHMENTS_PER_MESSAGE:
                raise HTTPException(422, f"At most {MAX_ATTACHMENTS_PER_MESSAGE} files with one message")
            for file_id in files:
                pending = c.execute(f"SELECT message_id FROM {p}conversation_attachments WHERE id=? AND conversation_id=?",
                                    (file_id, row["id"])).fetchone()
                if not pending or pending[0] != "":
                    raise HTTPException(409, "That file was already sent or is not in this conversation")
            _append(chat, request_id, "user", content)
            for file_id in files:
                c.execute(f"UPDATE {p}conversation_attachments SET message_id=? WHERE id=?", (request_id, file_id))
            c.execute(f"""UPDATE {p}conversations SET chat=?, revision=revision+1, updated_at=?, pending_key=?, pending_since=?
                WHERE id=?""", (pack(chat), NOW(), lease, NOW(), row["id"]))
            has_files = c.execute(
                f"SELECT 1 FROM {p}conversation_attachments WHERE conversation_id=? AND message_id!='' LIMIT 1",
                (row["id"],),
            ).fetchone() is not None
    assistant_id = row["assistant_id"]
    offered = []

    def settle(answer_text=None, interrupted=False, *, rejected=False):
        """Store what came back, once, and release the conversation."""
        with closing(db.get_connection()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            current = c.execute(f"SELECT chat FROM {p}conversations WHERE id=? AND pending_key=?", (row["id"], lease)).fetchone()
            if current is None:
                return False
            if rejected:
                # The provider failed. Restore this writer's previous history, preserving
                # files as unsent and a monotonically increasing revision for other tabs.
                c.execute(f"""UPDATE {p}conversations SET chat=?, revision=revision+1, updated_at=?,
                    pending_key=NULL, pending_since=NULL WHERE id=? AND pending_key=?""",
                          (row["chat"], NOW(), row["id"], lease))
                c.execute(f"""UPDATE {p}conversation_attachments SET message_id=''
                    WHERE conversation_id=? AND message_id=?""", (row["id"], request_id))
            elif answer_text:
                saved = json.loads(current[0])
                shown = figure_links.cited(answer_text, offered)
                _append(saved, str(uuid4()), "assistant", answer_text, **({"interrupted": True} if interrupted else {}),
                        **({"figures": shown} if shown else {}))
                c.execute(f"""UPDATE {p}conversations SET chat=?, revision=revision+1, updated_at=?, pending_key=NULL,
                    pending_since=NULL WHERE id=? AND pending_key=?""", (pack(saved), NOW(), row["id"], lease))
            else:
                c.execute(f"UPDATE {p}conversations SET pending_key=NULL, pending_since=NULL WHERE id=? AND pending_key=?",
                          (row["id"], lease))

        return True

    def what_was_said():
        attached = {}
        if has_files:
            # The turn has bound the files to the question. Read the actual bytes
            # after releasing SQLite's write lock, outside the async event loop.
            with closing(db.get_connection()) as conn:
                attached = _files_by_message(conn, p, row["id"])
        said = []
        for m in line:
            if m["role"] == "user" and m["id"] in attached:
                said.extend(model_messages(m.get("content", ""), attached[m["id"]], pictures))
            else:
                said.append({"role": m["role"], "content": m.get("content", "")})
        return said + model_messages(content, attached.get(request_id, []), pictures)

    try:
        from starlette.concurrency import run_in_threadpool
        said = await run_in_threadpool(what_was_said) if has_files else what_was_said()
        answer = await run_lamb_assistant({"messages": said, "stream": True},
                                          assistant_id, conversation=Conversation("core", row["id"], str(key.id)), key=key,
                                          **({"show_figures": True} if show_figures else {}))
        offered = getattr(answer, "figures", None) or []
        status = getattr(answer, "status_code", 500)
        if status >= 500:
            raise ProviderFailure(timeout=status == 504)
        if status != 200 or not hasattr(answer, "body_iterator"):
            raise HTTPException(502, "The assistant could not answer")
    except ReaderUnavailable:
        settle(rejected=True)
        raise HTTPException(503, {"code": "readerBusy", "message": "The document reader is busy. Please try again."}) from None
    except ProviderFailure as problem:
        settle(rejected=True)
        if receipt is not None:
            receipt.failure = ProviderFailure(timeout=problem.status == 504)

        async def rejected_turn():
            yield ("error", "interrupted")

        return rejected_turn()
    except HTTPException:
        settle(rejected=True)  # Refused before any answer: the question is still the writer's draft.
        raise
    except BaseException:
        settle()
        raise

    async def events():
        # A consumer may stop before the first byte or between any two deltas.
        reply = ReplyText()
        outcome, detail = "interrupted", None
        rejection = None
        renewed = NOW()
        try:
            yield None  # Primed before returning so an immediate aclose() also settles the turn.
            async for chunk in answer.body_iterator:
                now = NOW()
                if now - renewed >= max(1, LEASE_SECONDS // 3):
                    with closing(db.get_connection()) as c, c:
                        changed = c.execute(f"""UPDATE {p}conversations SET pending_since=?
                            WHERE id=? AND pending_key=?""", (now, row["id"], lease)).rowcount
                    if not changed:
                        raise RuntimeError("The conversation now has another writer")
                    renewed = now
                for value in reply.feed(chunk):
                    yield ("delta", value)
            if reply.complete:
                outcome = "completed"
        except ModelRefusal as problem:
            outcome, detail = "refused", problem.code
        except ErrorEvent as event:
            if event.refused:
                outcome, detail = "refused", event.refused
            else:
                failure = ProviderFailure(timeout=event.timeout)
                outcome, detail = "failed", failure.code
                rejection = failure.code
                if receipt is not None:
                    receipt.failure = failure
        except Exception as problem:
            # Store only real deltas, never a provider diagnostic masquerading as a reply.
            outcome, detail = "failed", type(problem).__name__
            if isinstance(problem, ProviderFailure):
                rejection = problem.code
                detail = rejection
                if receipt is not None:
                    receipt.failure = ProviderFailure(timeout=problem.status == 504)
        finally:
            if detail == RequestTooLong.code:
                rejection = detail  # The question stays a draft: its writer can shorten it or move it.
            if receipt is not None and detail in REFUSALS:
                receipt.failure = REFUSALS[detail]()
            try:
                if not settle(reply.text, interrupted=outcome != "completed", rejected=bool(rejection)):
                    outcome, detail = "interrupted", "writer_replaced"
            except Exception as problem:
                logger.error("Could not save an assistant reply (%s)", type(problem).__name__)
                outcome, detail = "failed", "save_failed"
                try:
                    settle()  # A failed write must not hold the conversation for five minutes.
                except Exception:
                    pass  # The lease still expires if storage remains unavailable.
            finally:
                finish_stream = getattr(answer, "finish_stream", None)
                if finish_stream is not None:
                    finish_stream(outcome, detail)
                usage = getattr(answer, "usage_out", None)
                if receipt is not None and outcome == "completed" and usage:
                    receipt.usage = dict(usage)
                if hasattr(answer.body_iterator, "aclose"):
                    await answer.body_iterator.aclose()
        failure = detail if outcome == "refused" else "interrupted"
        yield ("done", None) if outcome == "completed" else ("error", failure)

    stream = events()
    await anext(stream)
    return stream


def read(c, p, key, conversation_id):
    """The conversation as its key holder reads it back (no starting prompt: the core applies it)."""
    row = load(c, p, key, conversation_id)
    if not row:
        return None
    return {"id": row["id"], "assistant_id": row["assistant_id"], "revision": row["revision"],
            "created_at": row["created_at"], "updated_at": row["updated_at"], "messages": messages(row),
            "attachments": attachments(c, p, row["id"])}


# ------------------------------------------------------------ an outside application's turn

def remove(c, p, key, conversation_id) -> bool:
    """An application deletes a conversation of its own key. A conversation an activity indexes
    is never deleted this way (activities keep theirs until the activity is purged)."""
    row = load(c, p, key, conversation_id)
    if not row or c.execute(f"SELECT 1 FROM {p}activity_conversations WHERE conversation_id=?", (row["id"],)).fetchone():
        return False
    c.execute(f"DELETE FROM {p}conversation_attachments WHERE conversation_id=?", (row["id"],))
    c.execute(f"DELETE FROM {p}conversation_prompts WHERE chat_id=?", (row["id"],))
    c.execute(f"DELETE FROM {p}conversation_assistants WHERE conversation_id=?", (row["id"],))
    c.execute(f"DELETE FROM {p}conversations WHERE id=? AND key_id=?", (row["id"], key.id))
    return True


async def api_turn(db, key, assistant_id, conversation_id, messages, *, stream, model, headers=None,
                   include_usage=False):
    """A turn of an outside application in a conversation of its key, in the OpenAI format.

    The stored conversation is the history: the application sends its new message last, and
    whatever came before it in the request is not used. The answer is stored as for any turn."""
    import sqlite3
    from fastapi.responses import JSONResponse, StreamingResponse

    if not messages or not isinstance(messages[-1], dict) or messages[-1].get("role") != "user":
        raise HTTPException(400, "The last message must be the new user message.")
    p = db.table_prefix
    with closing(db.get_connection()) as c:
        c.row_factory = sqlite3.Row
        row = load(c, p, key, conversation_id)
    if not row:
        raise HTTPException(404, "Conversation not found.")
    if row["assistant_id"] != int(assistant_id):
        raise HTTPException(400, "This conversation belongs to another assistant.")
    receipt = TurnReceipt()
    events = await turn(db, key, row["id"], messages[-1].get("content"), row["revision"], uuid4(), receipt=receipt)
    answer_id, created = "chatcmpl-" + uuid4().hex, NOW()

    def chunk(delta, finish=None, **extra):
        if include_usage:
            extra["usage"] = None
        return "data: " + json.dumps({"id": answer_id, "object": "chat.completion.chunk", "created": created, "model": model,
                                      "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **extra}) + "\n\n"

    def error_response():
        if receipt.failure:
            return {"error": receipt.failure.error(), "conversation_id": row["id"]}, receipt.failure.status
        return {"error": {"message": "The answer was interrupted", "type": "interrupted"},
                "conversation_id": row["id"]}, 502

    if stream:
        async def sse():
            async with aclosing(events):
                async for kind, value in events:
                    if kind == "delta":
                        yield chunk({"content": value})
                    elif kind == "done":
                        yield chunk({}, "stop", conversation_id=row["id"])
                        if include_usage and receipt.usage:
                            event = {"id": answer_id, "object": "chat.completion.chunk", "created": created,
                                     "model": model, "choices": [], "usage": receipt.usage}
                            yield "data: " + json.dumps(event) + "\n\n"
                        yield "data: [DONE]\n\n"
                    else:
                        yield "data: " + json.dumps(error_response()[0]) + "\n\n"
        return StreamingResponse(sse(), media_type="text/event-stream", headers=headers or {})
    pieces, finished = [], False
    async with aclosing(events):
        async for kind, value in events:
            if kind == "delta":
                pieces.append(value)
            elif kind == "done":
                finished = True
    if not finished:
        error, status = error_response()
        return JSONResponse(error, status_code=status, headers=headers or {})
    return JSONResponse({"id": answer_id, "object": "chat.completion", "created": created, "model": model,
                         "conversation_id": row["id"],
                         **({"usage": receipt.usage} if receipt.usage else {}),
                         "choices": [{"index": 0, "message": {"role": "assistant", "content": "".join(pieces)},
                                      "finish_reason": "stop"}]}, headers=headers or {})
