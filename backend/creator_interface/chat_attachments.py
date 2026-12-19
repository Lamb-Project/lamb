"""Temporary attachments for a single Creator question. Only the ordinary conversation persists."""
import json

import anyio
from fastapi import HTTPException
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as FormError

from lamb import conversations
from lamb.attachment_text import ReaderUnavailable
from lamb.attachment_rules import creator_policy

# A question and previous turns can take up to 1 MiB in an attachment request.
MESSAGE_BYTES = 1024 * 1024
FORM_OVERHEAD = 16 * 1024
WORKERS = anyio.CapacityLimiter(2)


def problem(status, code):
    return HTTPException(status, {"code": code})


def policy(db, assistant_id):
    current = creator_policy(db, assistant_id)
    if not current:
        raise HTTPException(404, "Assistant not found")
    return current


def _check(current, sizes):
    if not current["enabled"]:
        raise problem(403, "uploadsOff")
    if len(sizes) > current["max_files"]:
        raise problem(422, "tooManyFiles")
    if sum(length for length, _ in sizes) > current["max_bytes"]:
        raise problem(413, "tooLarge")
    for length, picture in sizes:
        if length > current["limit_bytes"]:
            raise problem(413, "tooLarge")
        if picture and not current["pictures"]:
            raise problem(422, "noPictures")


def _prepare(files, question):
    # No attachment table, text cache, static uploads or provider file store for Creator files.
    prepared = []
    for name, mime, data in files:
        if mime not in conversations.IMAGE_TYPES:
            try:
                content = conversations.document_preview(mime, data)
            except ReaderUnavailable:
                raise problem(503, "readerBusy") from None
            if not content.strip():
                raise problem(422, "noText")
            if len(content) > conversations.MAX_ATTACHED_TEXT:
                raise problem(413, "tooMuchText")
            data, mime = content.encode("utf-8"), "text/plain"
        prepared.append((name, mime, data, None))
    return conversations.model_messages(question, prepared)


async def read(request, db, assistant_id):
    """Check policy before parsing and once more after extraction, before saving a question."""
    current = policy(db, assistant_id)
    _check(current, [])
    size = request.headers.get("content-length", "")
    if not size.isdecimal():
        raise problem(411, "missingSize")
    bound = min(current["max_bytes"], current["limit_bytes"] * current["max_files"])
    if int(size) > MESSAGE_BYTES + FORM_OVERHEAD + bound:
        raise problem(413, "tooLarge")
    files, sizes = [], []
    try:
        async with request.form(max_files=current["max_files"], max_fields=1) as form:
            if set(form) != {"payload", "files"} or not isinstance(form["payload"], str):
                raise problem(422, "invalidUpload")
            if len(form["payload"].encode("utf-8")) > MESSAGE_BYTES:
                raise problem(413, "tooLarge")
            body = json.loads(form["payload"])
            messages = body.get("messages") if isinstance(body, dict) else None
            if (not isinstance(messages, list) or not messages
                    or not all(isinstance(m, dict) for m in messages)
                    or messages[-1].get("role") != "user"):
                raise problem(422, "invalidUpload")
            question = messages[-1].get("content")
            if not isinstance(question, str) or not question.strip():
                raise problem(422, "invalidUpload")
            for file in form.getlist("files"):
                if not isinstance(file, UploadFile):
                    raise problem(422, "invalidUpload")
                name = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
                name = "".join(ch for ch in name if ch.isprintable()).strip()[:200]
                data = await file.read(current["limit_bytes"] + 1)
                _check(current, sizes + [(len(data), False)])
                kind = conversations.sniff(data, name) if name and data else None
                if kind is None:
                    raise problem(415, "fileType")
                sizes.append((len(data), kind[0] == "image"))
                _check(current, sizes)
                files.append((name, kind[1], data))
    except HTTPException:
        raise
    except FormError as exc:
        if str(exc.detail).startswith("Too many files"):
            raise problem(422, "tooManyFiles") from exc
        raise problem(422, "invalidUpload") from exc
    except (ValueError, RecursionError) as exc:
        raise problem(422, "invalidUpload") from exc
    messages = await anyio.to_thread.run_sync(_prepare, files, question, limiter=WORKERS)
    _check(policy(db, assistant_id), sizes)
    return body, messages
