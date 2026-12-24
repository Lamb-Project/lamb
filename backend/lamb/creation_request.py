"""One ID per creation. Keep receipts small, scoped to the signed-in actor and operation."""
from dataclasses import dataclass
import hashlib
import json
import time
from uuid import UUID

from fastapi import HTTPException


RETENTION = 3 * 24 * 60 * 60


def digest(value):
    encoded = json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class CreationRequest:
    owner: str
    operation: str
    number: str
    fingerprint: str

    @classmethod
    def read(cls, request, user, operation, content):
        key = request.headers.get("Idempotency-Key")
        if key is None:
            return None
        try:
            number = str(UUID(key))
        except (ValueError, AttributeError):
            raise HTTPException(422, "Idempotency-Key must be a UUID") from None
        team = getattr(getattr(request.state, "team_auth", None), "team", None) or {}
        owner = [user.get("organization_id"), user.get("id") or user["email"],
                 team.get("team_id"), team.get("member_id"), team.get("student_id")]
        return cls(digest(owner), operation, number, digest(content))

    @property
    def identity(self):
        return self.owner, self.operation, self.number

    def begin(self, cursor, prefix):
        """Begin the caller's write transaction. Commit the receipt and resource together."""
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute(f"DELETE FROM {prefix}creation_requests WHERE expires_at <= ?", (int(time.time()),))
        row = cursor.execute(f"""SELECT fingerprint, resource_id FROM {prefix}creation_requests
            WHERE owner=? AND operation=? AND request_id=?""", self.identity).fetchone()
        if row is None:
            return None
        if row[0] != self.fingerprint:
            raise HTTPException(409, "This request number was already used with different content")
        if row[1] is None:
            raise HTTPException(409, "This request is still pending. Try again shortly.",
                                headers={"Retry-After": "3"})
        return row[1]

    def record(self, cursor, prefix, resource_id):
        cursor.execute(f"""INSERT INTO {prefix}creation_requests
            (owner, operation, request_id, fingerprint, resource_id, expires_at) VALUES (?,?,?,?,?,?)""",
            (*self.identity, self.fingerprint, resource_id, int(time.time()) + RETENTION))

    def finish(self, cursor, prefix, resource_id):
        """Complete a reservation for a paid operation without locking SQLite during inference."""
        cursor.execute(f"""UPDATE {prefix}creation_requests SET resource_id=?
            WHERE owner=? AND operation=? AND request_id=? AND fingerprint=? AND resource_id IS NULL""",
            (resource_id, *self.identity, self.fingerprint))
        if cursor.rowcount != 1:
            raise HTTPException(409, "The original request is no longer pending")


def expire_creations(db):
    from contextlib import closing
    connection = db.get_connection()
    if connection is None:
        return
    with closing(connection), connection:
        cutoff = int(time.time())
        for table in ('creation_requests', 'rubric_drafts'):
            connection.execute(f"DELETE FROM {db.table_prefix}{table} WHERE expires_at <= ?", (cutoff,))
