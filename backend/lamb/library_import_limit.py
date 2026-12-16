"""Shared rolling Library import limits. One row per admitted request."""
from contextlib import closing
import os
import sqlite3
import time


def migrate(cursor, prefix):
    table = f"{prefix}library_imports"
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {table} (
        user_id INTEGER NOT NULL,
        organization_id INTEGER NOT NULL,
        at_ms INTEGER NOT NULL
    )""")
    for field in ("user_id", "organization_id"):
        cursor.execute(f"CREATE INDEX IF NOT EXISTS {table}_{field} ON {table}({field}, at_ms)")
    cursor.execute(f"CREATE INDEX IF NOT EXISTS {table}_expiry ON {table}(at_ms)")


def _threshold(name, default):
    try:
        value = int(os.getenv(name, default))
    except ValueError:
        return default
    return value if 0 < value <= 2**63 - 1 else default


def _clock_ms():
    return time.time_ns() // 1_000_000


def reserve(db, user_id: int, organization_id: int) -> int:
    """Return zero after admission, or whole seconds until both limits allow a new attempt.

    Start the write transaction before measuring the windows. This keeps simultaneous
    requests from spending the last slot twice, even on different server processes.
    """
    limits = (
        ("user_id", user_id, 60_000, _threshold("LAMB_LIBRARY_IMPORTS_PER_USER_MINUTE", 10)),
        ("organization_id", organization_id, 3_600_000, _threshold("LAMB_LIBRARY_IMPORTS_PER_ORG_HOUR", 100)),
    )
    table = f"{db.table_prefix}library_imports"
    connection = db.get_connection()
    if connection is None:
        raise sqlite3.OperationalError("Cannot check Library limits")
    with closing(connection), connection:
        connection.execute("BEGIN IMMEDIATE")
        now = _clock_ms()
        connection.execute(f"DELETE FROM {table} WHERE at_ms <= ?", (now - 3_600_000,))
        wait = 0
        for field, identifier, duration, maximum in limits:
            # The Nth most recent request governs expiry, even if an operator
            # has lowered the limit since the requests were admitted.
            row = connection.execute(
                f"SELECT at_ms FROM {table} WHERE {field} = ? AND at_ms > ? "
                "ORDER BY at_ms DESC LIMIT 1 OFFSET ?",
                (identifier, now - duration, maximum - 1),
            ).fetchone()
            if row:
                wait = max(wait, row[0] + duration - now)
        if wait:
            return (wait + 999) // 1000
        connection.execute(
            f"INSERT INTO {table}(user_id, organization_id, at_ms) VALUES(?, ?, ?)",
            (user_id, organization_id, now),
        )
        return 0
