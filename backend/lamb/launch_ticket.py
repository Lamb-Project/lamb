"""One-use transfers from an LTI launch to an activity page."""
from contextlib import closing
import hashlib
import json
import secrets
import time


def migrate(cursor, prefix):
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {prefix}launch_tickets (
        digest TEXT PRIMARY KEY, purpose TEXT NOT NULL, activity_id INTEGER NOT NULL,
        view_id TEXT NOT NULL, claims TEXT NOT NULL, expires_at REAL NOT NULL
    )""")
    cursor.execute(f"""CREATE INDEX IF NOT EXISTS {prefix}launch_tickets_expiry
        ON {prefix}launch_tickets(expires_at)""")


def _digest(ticket):
    return hashlib.sha256(ticket.encode()).hexdigest()


def issue(db, purpose, activity_id, claims, *, view_id="", lifetime=90):
    """Only the browser receives the code. A transfer cannot extend a session."""
    now = time.time()
    deadline = now + lifetime
    expires = min(deadline, claims.get("exp", deadline))
    ticket = secrets.token_urlsafe(32)
    table = f"{db.table_prefix}launch_tickets"
    with closing(db.get_connection()) as conn, conn:
        conn.execute(f"DELETE FROM {table} WHERE expires_at<=?", (now,))
        conn.execute(f"""INSERT INTO {table}
                     (digest, purpose, activity_id, view_id, claims, expires_at)
                     VALUES (?, ?, ?, ?, ?, ?)""",
                     (_digest(ticket), purpose, activity_id, view_id, json.dumps(claims), expires))
    return ticket


def redeem(db, purpose, ticket, *, activity_id=None, view_id=""):
    """Match the destination and spend the ticket before handing claims to a caller.

    A route without an activity number must use the activity in the stored claims.
    """
    if not ticket or len(ticket) > 128:
        return None
    table = f"{db.table_prefix}launch_tickets"
    digest = _digest(ticket)
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(f"""SELECT activity_id, claims FROM {table}
                            WHERE digest=? AND purpose=? AND view_id=? AND expires_at>?""",
                           (digest, purpose, view_id, time.time())).fetchone()
        if not row:
            return None
        claims = json.loads(row[1])
        if activity_id is None:
            activity_id = claims.get("activity_id")
        if row[0] != activity_id:
            return None
        conn.execute(f"DELETE FROM {table} WHERE digest=?", (digest,))
    return claims
