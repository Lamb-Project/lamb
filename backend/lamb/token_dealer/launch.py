"""Short handoffs from a validated course launch to the server-rendered key pages."""
from contextlib import closing
import hashlib
import json
import secrets
import time

from fastapi import HTTPException


LIFETIME = 90


def migrate(cursor, prefix):
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {prefix}token_dealer_launches (
        digest TEXT PRIMARY KEY, kind TEXT NOT NULL, claims TEXT NOT NULL, expires_at REAL NOT NULL
    )""")
    cursor.execute(f"""CREATE INDEX IF NOT EXISTS {prefix}token_dealer_launches_expiry
        ON {prefix}token_dealer_launches(expires_at)""")


def _digest(ticket):
    return hashlib.sha256(ticket.encode()).hexdigest()


def issue(db, claims, kind, message=None):
    """Keep the original expiry. The browser only needs an opaque, one-use code."""
    now = time.time()
    if (kind not in ("manage", "student") or not claims or claims.get("type") != kind
            or claims.get("scope") != "llm_access" or claims.get("exp", 0) <= now + 1):
        raise HTTPException(403, "Reopen the activity from your course.")
    record = dict(claims)
    record.pop("settings_error", None)
    if message:
        record["settings_error"] = message
    code = secrets.token_urlsafe(32)
    table = f"{db.table_prefix}token_dealer_launches"
    with closing(db.get_connection()) as c, c:
        c.execute(f"DELETE FROM {table} WHERE expires_at<=?", (now,))
        c.execute(f"INSERT INTO {table} (digest,kind,claims,expires_at) VALUES (?,?,?,?)",
                  (_digest(code), kind, json.dumps(record), min(record["exp"], now + LIFETIME)))
    return code


def consume(db, ticket, kind):
    """A second navigation must not receive the same course session."""
    if kind not in ("manage", "student") or not ticket or len(ticket) > 128:
        return None
    table = f"{db.table_prefix}token_dealer_launches"
    digest = _digest(ticket)
    with closing(db.get_connection()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(f"SELECT claims FROM {table} WHERE digest=? AND kind=? AND expires_at>?",
                        (digest, kind, time.time())).fetchone()
        if row:
            c.execute(f"DELETE FROM {table} WHERE digest=?", (digest,))
    return json.loads(row[0]) if row else None
