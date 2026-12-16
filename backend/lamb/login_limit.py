"""A limit on failed password sign-ins.

Review of 13 December 2026: the sign-in route had no limit of any kind, so a password could be
guessed at the speed of the server. Failures are counted per account address in the database,
so the limit holds across workers and restarts. A correct sign-in clears the count.

The count is per address of the account and not per caller, because behind a reverse proxy every
caller can look like the proxy. The price is that someone who keeps failing on purpose keeps that
one account out for the length of the window; the administrator's way back is the start-up
recovery (LAMB_STARTUP_OVERRIDE_ADMIN) or waiting for the window to pass.
"""
import os
import time
from contextlib import closing


def _setting(name, default, minimum):
    try:
        return max(minimum, int(os.getenv(name, default)))
    except (TypeError, ValueError):
        return default


def max_failures():
    return _setting("LAMB_LOGIN_MAX_FAILURES", 10, 1)


def window_seconds():
    return _setting("LAMB_LOGIN_WINDOW_SECONDS", 900, 1)


class TooManyAttempts(Exception):
    def __init__(self, retry_after):
        super().__init__("Too many failed sign-in attempts. Try again later.")
        self.retry_after = max(1, int(retry_after))


def migrate(cursor, prefix):
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {prefix}login_failures (
        email TEXT NOT NULL, at INTEGER NOT NULL)""")
    cursor.execute(f"""CREATE INDEX IF NOT EXISTS {prefix}login_failures_recent
        ON {prefix}login_failures(email, at)""")


def _key(email):
    return (email or "").strip().lower()[:320]


def check(db, email):
    """Raise TooManyAttempts when the account has used up its failures for the window."""
    now = int(time.time())
    with closing(db.get_connection()) as connection:
        rows = connection.execute(
            f"SELECT at FROM {db.table_prefix}login_failures WHERE email=? AND at>? ORDER BY at",
            (_key(email), now - window_seconds())).fetchall()
    if len(rows) >= max_failures():
        raise TooManyAttempts(rows[0][0] + window_seconds() - now)


def record_failure(db, email):
    now = int(time.time())
    with closing(db.get_connection()) as connection, connection:
        connection.execute(f"INSERT INTO {db.table_prefix}login_failures VALUES (?,?)", (_key(email), now))
        # Old rows of every address go at each write, so the table stays small.
        connection.execute(f"DELETE FROM {db.table_prefix}login_failures WHERE at<=?",
                           (now - max(window_seconds(), 86400),))


def clear(db, email):
    with closing(db.get_connection()) as connection, connection:
        connection.execute(f"DELETE FROM {db.table_prefix}login_failures WHERE email=?", (_key(email),))
