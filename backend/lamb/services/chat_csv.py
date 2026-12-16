"""Bounded CSV downloads from authorized chat projections, one record per visible message."""
import csv
import hashlib
import io
import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import quote

from lamb.native_chat import message_text, transcript_items

from anyio import CancelScope
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

COLUMNS = ("assistant_id", "assistant_name", "chat_id", "chat_title", "chat_created", "chat_updated",
           "user", "message_id", "parent_id", "on_current_branch", "role", "timestamp", "model", "content", "interrupted")


def cell(value):
    """Quote formula prefixes independently of CSV quoting, including in names and IDs."""
    text = "" if value is None else str(value)
    if text.startswith(("\t", "\r", "\n")) or text.lstrip(" \t\r\n\ufeff").startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def timestamp(raw):
    """Export UTC ISO dates. Some imported message timestamps are in milliseconds."""
    if raw is None or raw == "":
        return ""
    try:
        if isinstance(raw, (int, float)) or str(raw).replace(".", "", 1).isdigit():
            number = float(raw)
            stamp = datetime.fromtimestamp(number / 1000 if number >= 100_000_000_000 else number, timezone.utc)
        else:
            stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return ""


def records(row):
    """Export the selected line in order, followed by any retained alternatives."""
    chat = json.loads(row["chat"] or "{}")
    messages = (chat.get("history") or {}).get("messages") or {}
    try:
        line = transcript_items(chat)
    except ValueError:
        # Keep the authorized export readable if an older chat has a broken parent.
        line = []
    selected = {mid for mid, _ in line}
    common = (row["assistant_id"], row["assistant_name"], row["id"], row["title"] or "Untitled Chat",
              timestamp(row["created_at"]), timestamp(row["updated_at"]), row["user_label"])
    for mid, message in line + [(key, node) for key, node in messages.items() if key not in selected]:
        role = message.get("role")
        if role not in ("user", "assistant"):
            continue
        model = message.get("model") if role == "assistant" else ""
        yield (*common, mid, message.get("parentId"), int(mid in selected), role, timestamp(message.get("timestamp")),
               model if isinstance(model, str) else "", message_text(message.get("content")),
               int(bool(message.get("interrupted"))))


def disposition(name):
    safe = re.sub(r"[^\w .-]+", "-", name or "").strip(" .-_")[:80].strip() or "lamb"
    ascii_name = unicodedata.normalize("NFKD", safe).encode("ascii", "ignore").decode().strip() or "lamb"
    suffix = f"-chats-{datetime.now(timezone.utc).date().isoformat()}.csv"
    return f'attachment; filename="{ascii_name}{suffix}"; filename*=UTF-8\'\'{quote(safe + suffix)}'


class ChatCSV(StreamingResponse):
    """Stream a single SQLite snapshot. The audit entry must exist before sending any bytes."""

    def __init__(self, db, sql, params, *, name, organization_id, actor_id, target_type, target_id,
                 filters, lti_user_id=None):
        self.db = db
        self.count = 0
        self.finished = False
        # A filter can be a quote from a student's submission. Record its fingerprint, never the text.
        filters = {k: v for k, v in filters.items() if v is not None}
        if "search_content" in filters:
            filters["search_sha256"] = hashlib.sha256(filters.pop("search_content").encode()).hexdigest()
        self.details = {"filters": filters, "rows": 0, "status": "started"}
        self.event = db.write_audit_log(organization_id, actor_id, "chat.export.csv", target_type, str(target_id),
                                        self.details, actor_lti_user_id=lti_user_id)
        if self.event is None:
            raise HTTPException(503, "Unable to record the export. Try again later.")
        self._source = self._chunks(sql, params)
        super().__init__(self._source, media_type="text/csv", headers={
            "Content-Disposition": disposition(name), "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff", "X-Accel-Buffering": "no",
        })

    def _chunks(self, sql, params):
        # Starlette advances this iterator sequentially, but not necessarily on one pool
        # thread. This read-only connection belongs to this response alone.
        with closing(self.db.get_connection(check_same_thread=False)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            rows = connection.execute(sql, params)
            buf = io.StringIO(newline="")
            buf.write("\ufeff")
            writer = csv.writer(buf, lineterminator="\r\n")
            writer.writerow(COLUMNS)
            for row in rows:
                for record in records(row):
                    writer.writerow(map(cell, record))
                    self.count += 1
                    if buf.tell() >= 65536:
                        yield buf.getvalue().encode("utf-8")
                        buf.seek(0)
                        buf.truncate()
            if buf.tell():
                yield buf.getvalue().encode("utf-8")
        self.finished = True

    def _finish(self):
        self._source.close()
        self.details.update(rows=self.count, status="complete" if self.finished else "incomplete")
        with closing(self.db.get_connection()) as db, db:
            db.execute(f"UPDATE {self.db.table_prefix}audit_log SET details=? WHERE id=?",
                       (json.dumps(self.details), self.event))

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Release the read transaction and report partial work even on disconnect.
            with CancelScope(shield=True):
                await run_in_threadpool(self._finish)
