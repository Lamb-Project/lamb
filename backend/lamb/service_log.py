"""An admin can see failing services without reading anyone's requests.

Store one counter per organization, hour, service and known category. No free
text is ever stored. Reporting an incident must not break the original request.
"""
from contextlib import closing, contextmanager
import logging
import time

import httpx
import requests

logger = logging.getLogger(__name__)
SERVICES = ("knowledge", "retrieval", "model", "connector")
REASONS = ("configuration", "credentials", "rate_limit", "connection", "timeout", "unavailable", "unexpected")
HOUR = 3600
DAYS = 30
_BUSY_TIMEOUT_MS = 100


def create_schema(cursor, prefix):
    service = ", ".join(repr(v) for v in SERVICES)
    reason = ", ".join(repr(v) for v in REASONS)
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {prefix}service_incidents (
        organization_id INTEGER NOT NULL REFERENCES {prefix}organizations(id) ON DELETE CASCADE,
        hour INTEGER NOT NULL,
        service TEXT NOT NULL CHECK (service IN ({service})),
        reason TEXT NOT NULL CHECK (reason IN ({reason})),
        occurrences INTEGER NOT NULL CHECK (occurrences > 0),
        first_seen INTEGER NOT NULL,
        last_seen INTEGER NOT NULL,
        PRIMARY KEY (organization_id, hour, service, reason)
    )""")
    cursor.execute(f"""CREATE INDEX IF NOT EXISTS idx_{prefix}service_incidents_recent
                   ON {prefix}service_incidents (last_seen DESC, organization_id)""")


def classify(error=None, status=None):
    """Use structured status only. Provider SDKs often wrap a transport error."""
    for _ in range(6):
        code = (status or getattr(error, "status_code", None) or getattr(error, "status", None)
                or getattr(getattr(error, "response", None), "status_code", None))
        if code in (401, 403):
            return "credentials"
        if code == 429:
            return "rate_limit"
        if code in (408, 504) or isinstance(error, (TimeoutError, httpx.TimeoutException, requests.Timeout)):
            return "timeout"
        if code in (404, 502, 503):
            return "unavailable"
        if isinstance(error, (ConnectionError, httpx.NetworkError, requests.ConnectionError)):
            return "connection"
        if error is None:
            break
        error = getattr(error, "__cause__", None) or getattr(error, "__context__", None)
    return "unexpected"


def _since(now):
    return now - now % HOUR - (24 * DAYS - 1) * HOUR


def record(org_id, service, *, error=None, status=None, reason=None, db=None):
    """Best effort. Call with the resource's verified organization, never a request parameter."""
    try:
        if type(org_id) is not int or org_id < 1 or service not in SERVICES:
            return
        reason = reason or classify(error, status)
        if reason not in REASONS:
            return
        if db is None:
            from lamb.database_manager import LambDatabaseManager
            db = LambDatabaseManager()
        now = int(time.time())
        p = db.table_prefix
        with closing(db.get_connection()) as conn, conn:
            conn.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
            conn.execute(f"DELETE FROM {p}service_incidents WHERE last_seen < ?", (_since(now),))
            conn.execute(f"""INSERT INTO {p}service_incidents
                (organization_id, hour, service, reason, occurrences, first_seen, last_seen)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(organization_id, hour, service, reason) DO UPDATE SET
                    occurrences=occurrences + 1,
                    first_seen=min(first_seen, excluded.first_seen),
                    last_seen=max(last_seen, excluded.last_seen)""",
                         (org_id, now - now % HOUR, service, reason, now, now))
    except Exception:
        logger.warning("Service incident counter could not be updated")


def page(db, organization_id, *, limit, offset):
    """All organizations are available only to a site administrator."""
    p = db.table_prefix
    since = _since(int(time.time()))
    where = "i.last_seen >= ?"
    args = [since]
    if organization_id is not None:
        where += " AND i.organization_id = ?"
        args.append(organization_id)
    source = f"FROM {p}service_incidents i JOIN {p}organizations o ON o.id=i.organization_id WHERE {where}"
    with closing(db.get_connection()) as conn:
        conn.execute("BEGIN")
        total, events = conn.execute(f"SELECT COUNT(*), COALESCE(SUM(i.occurrences), 0) {source}", args).fetchone()
        rows = conn.execute(f"""SELECT o.name, o.slug, i.service, i.reason, i.occurrences, i.first_seen, i.last_seen
            {source} ORDER BY i.last_seen DESC, i.organization_id, i.service, i.reason LIMIT ? OFFSET ?""",
            [*args, limit, offset]).fetchall()
    fields = ("organization", "slug", "service", "reason", "occurrences", "first_seen", "last_seen")
    return {"days": DAYS, "since": since, "total": total, "occurrences": events,
            "items": [dict(zip(fields, row)) for row in rows]}


def kb_failure(user, *, error=None, status=None, reason=None):
    if isinstance(user, dict):
        record(user.get("organization_id"), "knowledge", error=error, status=status, reason=reason)


@contextmanager
def monitor(db, org_id, service, *, reason=None):
    """Keep the original exception. Ordinary request validation and cancellation are not outages."""
    try:
        yield
    except Exception as error:
        if reason or getattr(error, "status_code", None) not in (400, 409, 413, 415, 422):
            record(org_id, service, db=db, error=error, reason=reason)
        raise


def monitored_connector(db, org_id, connector):
    async def invoke(**kwargs):
        with monitor(db, org_id, "model"):
            return await connector(**kwargs)
    return invoke


async def monitored_stream(db, org_id, generator):
    with monitor(db, org_id, "model"):
        async for chunk in generator:
            yield chunk


def upstream_failure(status):
    return isinstance(status, int) and (status in (401, 403, 408, 429) or 500 <= status < 600)


async def kb_request(user, action, *args, **kwargs):
    """Observe actual KB calls, including a working health check followed by a failed request."""
    try:
        response = await action(*args, **kwargs)
    except httpx.RequestError as error:
        kb_failure(user, error=error)
        raise
    if upstream_failure(response.status_code):
        kb_failure(user, status=response.status_code)
    return response
