"""Consistent reads and transactional replacement for the Creator sharing editor."""
from contextlib import contextmanager
import time


class SharingConflict(Exception):
    """The editor opened an earlier version of this assistant's permissions."""


@contextmanager
def _connection(db):
    connection = db.get_connection()
    if connection is None:
        raise RuntimeError("The sharing directory is unavailable")
    try:
        with connection:
            yield connection, db.table_prefix
    finally:
        connection.close()


def directory(db, organization_id, except_user):
    """This directory can accept Teams as recipients. Ordinary user lists exclude them."""
    with _connection(db) as (c, p):
        rows = c.execute(f"""
            SELECT id, user_email, COALESCE(NULLIF(user_name, ''), user_email),
                   CASE WHEN auth_provider='team' THEN 'team' ELSE user_type END
            FROM {p}Creator_users WHERE organization_id=? AND id<>?
              AND COALESCE(user_type,'creator')<>'end_user'
            ORDER BY 3 COLLATE NOCASE, id
        """, (organization_id, except_user))
        return [{"id": uid, "email": email, "name": name, "user_type": kind or "creator"}
                for uid, email, name, kind in rows]


def _snapshot(c, p, assistant_id):
    rows = c.execute(f"""
        SELECT s.shared_with_user_id, u.user_email, COALESCE(NULLIF(u.user_name,''),u.user_email),
               s.shared_at, COALESCE(NULLIF(a.user_name,''),a.user_email)
        FROM {p}assistant_shares s
        LEFT JOIN {p}Creator_users u ON u.id=s.shared_with_user_id
        LEFT JOIN {p}Creator_users a ON a.id=s.shared_by_user_id
        WHERE s.assistant_id=? ORDER BY 3 COLLATE NOCASE, s.shared_with_user_id
    """, (assistant_id,))
    shares = []
    for uid, email, name, created, author in rows:
        if not email or not author:
            raise RuntimeError("An existing share could not be resolved")
        shares.append({"user_id": uid, "user_email": email, "user_name": name,
                       "shared_at": created, "shared_by_name": author})
    return shares


def read(db, assistant_id):
    """Database errors must reach the caller. An empty list means no recipients."""
    with _connection(db) as (c, p):
        return _snapshot(c, p, assistant_id)


def replace(db, assistant_id, actor, recipients, *, by_email, expected_user_ids=None):
    """Compare and replace under the same lock. Keep grant provenance for unchanged users."""
    with _connection(db) as (c, p):
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(f"SELECT organization_id FROM {p}assistants WHERE id=?", (assistant_id,)).fetchone()
        if not row:
            raise ValueError("Assistant not found")
        current = {item["user_id"] for item in _snapshot(c, p, assistant_id)}
        if expected_user_ids is not None and current != set(expected_user_ids):
            raise SharingConflict("Sharing changed while you were editing. Reload before saving.")

        desired = set()
        column = "user_email" if by_email else "id"
        for recipient in set(recipients):
            user = c.execute(f"SELECT id, user_type FROM {p}Creator_users WHERE {column}=? AND organization_id=?",
                             (recipient, row[0])).fetchone()
            # A retired account keeps an earlier share, but cannot receive a new one.
            if not user or (user[1] == "end_user" and user[0] not in current):
                raise PermissionError("Choose sharing recipients from this organization")
            desired.add(user[0])

        now = int(time.time())
        c.executemany(f"""
            INSERT INTO {p}assistant_shares (assistant_id, shared_with_user_id, shared_by_user_id, shared_at)
            VALUES (?, ?, ?, ?)
        """, [(assistant_id, uid, actor, now) for uid in sorted(desired - current)])
        c.executemany(f"DELETE FROM {p}assistant_shares WHERE assistant_id=? AND shared_with_user_id=?",
                      [(assistant_id, uid) for uid in sorted(current - desired)])
        saved = _snapshot(c, p, assistant_id)
        if {item["user_id"] for item in saved} != desired:
            raise RuntimeError("Incomplete change to assistant sharing")
        return saved
