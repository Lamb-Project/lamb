"""Keys that name the assistants they open, and one record per call.

Access design of 13 December 2026 (decisions 1 to 5, 30 and 31): every call to the model list
or to chat carries a key; a key records where it came from and names the assistants it opens;
no key opens everything; the system token opens nothing on the public routes; every call
leaves one line with its key and its outcome, and no text of the conversation.

Five origins:

- ``activity``: one per LTI activity, created on first use. It opens the assistants bound to the
  activity (and a file evaluation's evaluator). It has no secret: the chat runs inside LAMB and
  the key never leaves the server.
- ``creator_session``: one per Creator user, for the Creator's own chat. No secret; it opens what
  the signed-in session may use, decided by that session's own access rule.
- ``teacher``: a teacher's key for an application of their own. Secret, shown once, stored as a
  hash. It opens the assistants it names, while the teacher may still use them.
- ``org_admin`` and ``system_admin``: secret, scoped to the assistants they name, and expiring.
"""
import hashlib
import json
import secrets
import time
from contextlib import closing
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional, Set

from lamb.logging_config import get_logger
from lamb.teams import PERSONAL_ASSISTANT

logger = get_logger(__name__, component="ACCESS")

ORIGINS = ("activity", "teacher", "creator_session", "org_admin", "system_admin")
WITH_SECRET = ("teacher", "org_admin", "system_admin")
SECRET_PREFIX = "lamb_ak_"          # the prefix of the API keys issued since 0.8, which keep working
OUTCOMES = ("started", "completed", "interrupted", "refused", "failed")
DELETED_OWNER = "deleted_assistant@owi.com"


@dataclass(frozen=True)
class Key:
    id: int
    origin: str
    organization_id: Optional[int]
    owner_user_id: Optional[int] = None
    activity_id: Optional[int] = None
    label: Optional[str] = None
    # A Creator session decides with its own access rule, which is live and not enumerable.
    check: Optional[Callable[[int], bool]] = field(default=None, compare=False, repr=False)


def _now() -> int:
    return int(time.time())


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------------------- schema

def migrate(cursor, p):
    """Tables for keys and calls; the API keys issued before become teacher keys (decision 30)."""
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}access_keys (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        origin TEXT NOT NULL CHECK (origin IN ('activity','teacher','creator_session','org_admin','system_admin')),
        key_hash TEXT UNIQUE,
        key_prefix TEXT,
        label TEXT,
        organization_id INTEGER,
        owner_user_id INTEGER,            -- no foreign key: a key outlives its owner and then opens nothing
        activity_id INTEGER UNIQUE REFERENCES {p}lti_activities(id) ON DELETE SET NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked')),
        created_at INTEGER NOT NULL,
        created_by INTEGER,
        expires_at INTEGER,
        last_used_at INTEGER,
        revoked_at INTEGER,
        revoked_by INTEGER,
        legacy_api_key_id INTEGER UNIQUE,
        CHECK ((origin IN ('teacher','org_admin','system_admin')) = (key_hash IS NOT NULL)))""")
    cursor.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS {p}access_keys_one_session
        ON {p}access_keys(owner_user_id) WHERE origin='creator_session'""")
    cursor.execute(f"""CREATE INDEX IF NOT EXISTS {p}access_keys_owner ON {p}access_keys(owner_user_id, origin)""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}access_key_assistants (
        key_id INTEGER NOT NULL REFERENCES {p}access_keys(id) ON DELETE CASCADE,
        assistant_id INTEGER NOT NULL REFERENCES {p}assistants(id) ON DELETE CASCADE,
        PRIMARY KEY (key_id, assistant_id))""")
    # The trace. Plain integers and no foreign keys: it outlives the keys, assistants and
    # organizations it names. It never holds the text of a conversation.
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}call_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        key_id INTEGER NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('chat','models')),
        assistant_id INTEGER,
        organization_id INTEGER,
        conversation_id TEXT,
        started_at INTEGER NOT NULL,
        finished_at INTEGER,
        outcome TEXT NOT NULL CHECK (outcome IN ('started','completed','interrupted','refused','failed')),
        detail TEXT,
        model TEXT,
        provider TEXT,
        prompt_tokens INTEGER,
        completion_tokens INTEGER,
        total_tokens INTEGER,
        cost_usd REAL)""")
    cursor.execute(f"CREATE INDEX IF NOT EXISTS {p}call_log_key ON {p}call_log(key_id, started_at)")
    cursor.execute(f"CREATE INDEX IF NOT EXISTS {p}call_log_assistant ON {p}call_log(assistant_id, started_at)")
    _convert_api_keys(cursor, p)


def _table_exists(cursor, name):
    return cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _convert_api_keys(cursor, p):
    """Each key issued before keeps working and names the assistants its owner could open that day."""
    if not _table_exists(cursor, f"{p}api_keys"):
        return
    # A database too old or too partial to know who may use what converts its keys without
    # assistants: they then open nothing, which is the safe side.
    known = all(_table_exists(cursor, f"{p}{t}") for t in ("Creator_users", "assistants", "assistant_publish", "assistant_shares"))
    email = f"(SELECT u.user_email FROM {p}Creator_users u WHERE u.id = k.creator_user_id)" if known else "NULL"
    rows = cursor.execute(f"""SELECT k.id, k.key_hash, k.key_prefix, k.creator_user_id, k.organization_id, k.label,
        k.status, k.created_at, k.last_used_at, k.expires_at, {email}
        FROM {p}api_keys k
        WHERE NOT EXISTS (SELECT 1 FROM {p}access_keys a WHERE a.legacy_api_key_id = k.id)""").fetchall()
    for (old_id, key_hash, prefix, owner, org, label, status, created, used, expires, email) in rows:
        cursor.execute(f"""INSERT INTO {p}access_keys (origin, key_hash, key_prefix, label, organization_id,
            owner_user_id, status, created_at, created_by, expires_at, last_used_at, legacy_api_key_id)
            VALUES ('teacher',?,?,?,?,?,?,?,?,?,?,?)""",
                       (key_hash, prefix, label, org, owner, status, created, owner, expires, used, old_id))
        key_id = cursor.lastrowid
        if not known:
            continue
        for (assistant_id,) in cursor.execute(_published_for_teacher_sql(p), (email or "", org, owner or -1, org)).fetchall():
            cursor.execute(f"INSERT OR IGNORE INTO {p}access_key_assistants VALUES (?,?)", (key_id, assistant_id))


def _published_for_teacher_sql(p):
    """Published assistants a Creator user may open in an organization: owned, or shared with them."""
    published = (f"EXISTS (SELECT 1 FROM {p}assistant_publish ap WHERE ap.assistant_id = a.id "
                 f"AND ap.oauth_consumer_name IS NOT NULL AND ap.oauth_consumer_name != 'null')")
    return (f"SELECT a.id FROM {p}assistants a WHERE a.owner = ? AND a.organization_id = ? AND {published} "
            f"UNION SELECT a.id FROM {p}assistant_shares s JOIN {p}assistants a ON a.id = s.assistant_id "
            f"WHERE s.shared_with_user_id = ? AND a.organization_id = ? AND {published}")


# ------------------------------------------------------------------------------------- the keys

def _key(row) -> Key:
    return Key(id=row["id"], origin=row["origin"], organization_id=row["organization_id"],
               owner_user_id=row["owner_user_id"], activity_id=row["activity_id"], label=row["label"])


def _connect(db):
    import sqlite3
    connection = db.get_connection()
    connection.row_factory = sqlite3.Row
    return connection


KEY_COLUMNS = "id, origin, organization_id, owner_user_id, activity_id, label"


def for_activity(db, activity_id: int) -> Key:
    """The activity's key, created on first use. It has no secret and never leaves the server."""
    p = db.table_prefix
    with closing(_connect(db)) as c, c:
        row = c.execute(f"SELECT {KEY_COLUMNS} FROM {p}access_keys WHERE activity_id=? AND origin='activity'",
                        (activity_id,)).fetchone()
        if row:
            return _key(row)
        activity = c.execute(f"SELECT organization_id, activity_name FROM {p}lti_activities WHERE id=?",
                             (activity_id,)).fetchone()
        if not activity:
            raise LookupError(f"No activity {activity_id}")
        c.execute(f"""INSERT OR IGNORE INTO {p}access_keys (origin, label, organization_id, activity_id, created_at)
            VALUES ('activity', ?, ?, ?, ?)""", ((activity["activity_name"] or "")[:100], activity["organization_id"],
                                                activity_id, _now()))
        return _key(c.execute(f"SELECT {KEY_COLUMNS} FROM {p}access_keys WHERE activity_id=? AND origin='activity'",
                              (activity_id,)).fetchone())


def for_creator(db, auth) -> Key:
    """The key of a signed-in Creator user. What it opens is what that session may use."""
    p = db.table_prefix
    user_id = auth.user.get("id")
    organization_id = (auth.organization or {}).get("id")
    with closing(_connect(db)) as c, c:
        c.execute(f"""INSERT OR IGNORE INTO {p}access_keys (origin, organization_id, owner_user_id, created_at, created_by)
            VALUES ('creator_session', ?, ?, ?, ?)""", (organization_id, user_id, _now(), user_id))
        c.execute(f"UPDATE {p}access_keys SET organization_id=? WHERE origin='creator_session' AND owner_user_id=?",
                  (organization_id, user_id))
        row = c.execute(f"SELECT {KEY_COLUMNS} FROM {p}access_keys WHERE origin='creator_session' AND owner_user_id=?",
                        (user_id,)).fetchone()
    key = _key(row)
    return Key(**{**key.__dict__, "check": lambda assistant_id: auth.can_access_assistant(assistant_id, for_completion=True) != "none"})


def from_bearer(db, token: Optional[str]) -> Optional[Key]:
    """The key a caller presents, if it is a live key of LAMB. The system token is not one."""
    if not token or not token.startswith(SECRET_PREFIX):
        return None
    p = db.table_prefix
    with closing(_connect(db)) as c, c:
        row = c.execute(f"""SELECT {KEY_COLUMNS}, status, expires_at FROM {p}access_keys
            WHERE key_hash=? AND origin IN ('teacher','org_admin','system_admin')""", (digest(token),)).fetchone()
        if not row or row["status"] != "active":
            return None
        if row["expires_at"] and _now() > int(row["expires_at"]):
            return None
        owner = c.execute(f"SELECT id, user_email, organization_id, enabled, role FROM {p}Creator_users WHERE id=?",
                          (row["owner_user_id"],)).fetchone()
        if not owner or not owner["enabled"]:
            return None          # a disabled account's keys stop at once, like its sessions (#256)
        organization = c.execute(f"SELECT id, config FROM {p}organizations WHERE id=?", (row["organization_id"],)).fetchone()
        if not organization:
            return None
        if row["origin"] == "teacher":
            if owner["organization_id"] != row["organization_id"]:
                return None
            try:
                features = (json.loads(organization["config"] or "{}") or {}).get("features", {})
            except ValueError:
                features = {}
            if not features.get("api_access"):
                return None
        if row["origin"] == "org_admin" and not _holds_role(c, p, owner["id"], row["organization_id"]):
            return None
        if row["origin"] == "system_admin" and not _is_system_admin(c, p, owner):
            return None
        c.execute(f"UPDATE {p}access_keys SET last_used_at=? WHERE id=?", (_now(), row["id"]))
        return _key(row)


def _holds_role(c, p, user_id, organization_id):
    return c.execute(f"""SELECT 1 FROM {p}organization_roles WHERE user_id=? AND organization_id=? AND role IN ('admin','owner')""",
                     (user_id, organization_id)).fetchone() is not None


def _is_system_admin(c, p, owner):
    system = c.execute(f"SELECT id FROM {p}organizations WHERE slug='lamb'").fetchone()
    return bool(system) and owner["role"] == "admin" and owner["organization_id"] == system["id"]


# ------------------------------------------------------------------------- what a key opens

def activity_assistant_rows(c, p, activity_id: int):
    """The assistants an activity offers: bound ones in its organization, a file evaluation's
    evaluator, and for a direct chat the end user's own and granted published assistants."""
    rows = c.execute(f"""SELECT s.id AS id, s.name AS name FROM {p}lti_activity_assistants b
        JOIN {p}assistants s ON s.id=b.assistant_id JOIN {p}lti_activities a ON a.id=b.activity_id
        WHERE b.activity_id=? AND s.organization_id=a.organization_id AND s.owner!=? AND s.enabled=1
        UNION
        SELECT s.id AS id, s.name AS name FROM {p}direct_chat_activities d
        JOIN {p}Creator_users cu ON cu.id=d.account_id
        JOIN {p}assistants s ON s.organization_id=cu.organization_id
        JOIN {p}assistant_publish pub ON pub.assistant_id=s.id
        WHERE d.activity_id=? AND cu.enabled=1 AND s.enabled=1 AND (s.owner=cu.user_email OR EXISTS
            (SELECT 1 FROM {p}assistant_chat_grants g WHERE g.account_id=cu.id AND g.assistant_id=s.id))
        ORDER BY name,id""", (activity_id, DELETED_OWNER, activity_id)).fetchall()
    result = [dict(id=r[0], name=r[1]) for r in rows]
    activity = c.execute(f"SELECT activity_type, setup_config, organization_id FROM {p}lti_activities WHERE id=?",
                         (activity_id,)).fetchone()
    if activity and activity[0] == "file_evaluation":
        try:
            evaluator = int((json.loads(activity[1] or "{}") or {}).get("evaluator_id") or 0)
        except (TypeError, ValueError):
            evaluator = 0
        named = c.execute(f"SELECT id, name FROM {p}assistants WHERE id=? AND organization_id=? AND owner!=? AND enabled=1",
                          (evaluator, activity[2], DELETED_OWNER)).fetchone() if evaluator else None
        if named and named[0] not in {r["id"] for r in result}:
            result.append(dict(id=named[0], name=named[1]))
    from lamb.completions.image_access import blocked_assistants
    blocked = blocked_assistants(c, p, (row["id"] for row in result))
    return [row for row in result if row["id"] not in blocked]


def assistant_ids(db, key: Key) -> Set[int]:
    """What the key opens now. Not defined for a Creator session, whose rule is live: use opens()."""
    if key.check is not None or key.origin == "creator_session":
        raise ValueError("A Creator session key is checked per assistant, not listed")
    p = db.table_prefix
    with closing(_connect(db)) as c, c:
        live = c.execute(f"SELECT status, expires_at FROM {p}access_keys WHERE id=?", (key.id,)).fetchone()
        if not live or live["status"] != "active" or (live["expires_at"] and _now() > int(live["expires_at"])):
            return set()
        if key.origin == "activity":
            if not key.activity_id:
                return set()
            active = c.execute(f"SELECT 1 FROM {p}lti_activities WHERE id=? AND status='active'", (key.activity_id,)).fetchone()
            return {r["id"] for r in activity_assistant_rows(c, p, key.activity_id)} if active else set()
        named = {r[0] for r in c.execute(
            f"""SELECT ak.assistant_id FROM {p}access_key_assistants ak
                JOIN {p}assistants a ON a.id=ak.assistant_id AND a.enabled=1 WHERE ak.key_id=?""", (key.id,)
        )}
        if not named:
            return set()
        from lamb.completions.image_access import blocked_assistants
        named -= blocked_assistants(c, p, named)
        if key.origin == "teacher":
            owner = c.execute(f"SELECT id, user_email FROM {p}Creator_users WHERE id=?", (key.owner_user_id,)).fetchone()
            if not owner:
                return set()
            usable = {r[0] for r in c.execute(_published_for_teacher_sql(p),
                                              (owner["user_email"], key.organization_id, owner["id"], key.organization_id))}
            return named & usable
        published = {r[0] for r in c.execute(f"""SELECT a.id FROM {p}assistants a JOIN {p}assistant_publish ap ON ap.assistant_id=a.id
            WHERE ap.oauth_consumer_name IS NOT NULL AND ap.oauth_consumer_name != 'null' AND a.owner != ?
            AND {PERSONAL_ASSISTANT}
            {"AND a.organization_id = ?" if key.origin == "org_admin" else ""}""",
            (DELETED_OWNER, key.organization_id) if key.origin == "org_admin" else (DELETED_OWNER,))}
        return named & published


def opens(db, key: Optional[Key], assistant_id: int) -> bool:
    if key is None:
        return False
    if key.check is not None:
        return bool(key.check(int(assistant_id)))
    return int(assistant_id) in assistant_ids(db, key)


# --------------------------------------------------------------------- issuing and revoking

class KeyScopeChanged(ValueError):
    """The teacher or an assistant moved after the picker was loaded."""


def _check_scope(c, p, origin, organization, owner_id, assistants):
    owner = c.execute(f"SELECT id, enabled, organization_id, role FROM {p}Creator_users WHERE id=?",
                      (owner_id,)).fetchone()
    if (not owner or not owner["enabled"]
            or (origin == "teacher" and owner["organization_id"] != organization)
            or (origin == "org_admin" and not _holds_role(c, p, owner_id, organization))
            or (origin == "system_admin" and not _is_system_admin(c, p, owner))):
        raise KeyScopeChanged
    for start in range(0, len(assistants), 500):
        group = assistants[start:start + 500]
        marks = ",".join("?" for _ in group)
        count, = c.execute(f"SELECT COUNT(*) FROM {p}assistants WHERE organization_id=? AND id IN ({marks})",
                           (organization, *group)).fetchone()
        if count != len(group):
            raise KeyScopeChanged


def issue(db, *, origin: str, organization_id: int, owner_user_id: int, assistant_ids: Iterable[int],
          label: Optional[str] = None, expires_at: Optional[int] = None, created_by: Optional[int] = None):
    """A key with a secret, naming its assistants. Returns (row as dict, secret); the secret is shown once."""
    if origin not in WITH_SECRET:
        raise ValueError(f"Keys of origin {origin} have no secret and are not issued")
    named = sorted({int(a) for a in assistant_ids})
    if not named:
        raise ValueError("A key must name at least one assistant")
    if origin in ("org_admin", "system_admin") and not expires_at:
        raise ValueError("An administrator's key must expire")
    secret = SECRET_PREFIX + secrets.token_urlsafe(32)
    p = db.table_prefix
    with closing(_connect(db)) as c, c:
        # Serialize issuance with organization transfer. Whichever writes second
        # sees either an active key or the new organizations of its resources.
        c.execute("BEGIN IMMEDIATE")
        _check_scope(c, p, origin, organization_id, owner_user_id, named)
        key_id = c.execute(f"""INSERT INTO {p}access_keys (origin, key_hash, key_prefix, label, organization_id, owner_user_id,
            created_at, created_by, expires_at) VALUES (?,?,?,?,?,?,?,?,?)""",
            (origin, digest(secret), secret[:12], label, organization_id, owner_user_id, _now(),
             created_by or owner_user_id, expires_at)).lastrowid
        c.executemany(f"INSERT INTO {p}access_key_assistants VALUES (?,?)", [(key_id, a) for a in named])
    return describe(db, key_id), secret


def describe(db, key_id: int) -> Optional[dict]:
    p = db.table_prefix
    with closing(_connect(db)) as c:
        row = c.execute(f"""SELECT id, origin, key_prefix, label, organization_id, owner_user_id, activity_id, status,
            created_at, created_by, expires_at, last_used_at, revoked_at FROM {p}access_keys WHERE id=?""", (key_id,)).fetchone()
        if not row:
            return None
        if row["origin"] in ("org_admin", "system_admin"):
            named = [r[0] for r in c.execute(f"""SELECT ak.assistant_id FROM {p}access_key_assistants ak
                JOIN {p}assistants a ON a.id=ak.assistant_id
                WHERE ak.key_id=? AND {PERSONAL_ASSISTANT} ORDER BY 1""", (key_id,))]
        else:
            named = [r[0] for r in c.execute(f"SELECT assistant_id FROM {p}access_key_assistants WHERE key_id=? ORDER BY 1", (key_id,))]
    return {**dict(row), "assistant_ids": named}


def teacher_published(db, organization_id, user_id, email):
    """Offer the same personal and directly shared publications that a teacher key opens."""
    from lamb.completions.image_access import blocked_assistants

    p = db.table_prefix
    with closing(_connect(db)) as c:
        rows = c.execute(f"""SELECT id, name FROM {p}assistants
            WHERE enabled=1 AND id IN ({_published_for_teacher_sql(p)}) ORDER BY name, id""",
            (email, organization_id, user_id, organization_id)).fetchall()
        blocked = blocked_assistants(c, p, (row["id"] for row in rows))
        return [dict(row) for row in rows if row["id"] not in blocked]


def organization_published(db, organization_id: int) -> list:
    """The published assistants of an organization: what an administrator's key may name (decision 3)."""
    p = db.table_prefix
    with closing(_connect(db)) as c:
        rows = c.execute(f"""SELECT DISTINCT a.id, a.name FROM {p}assistants a JOIN {p}assistant_publish ap ON ap.assistant_id=a.id
            WHERE a.organization_id=? AND a.owner != ? AND ap.oauth_consumer_name IS NOT NULL AND ap.oauth_consumer_name != 'null'
                AND {PERSONAL_ASSISTANT}
            ORDER BY a.name, a.id""", (organization_id, DELETED_OWNER)).fetchall()
    return [{"id": r[0], "name": r[1]} for r in rows]


def organization_keys(db, organization_id: int) -> list:
    """The keys administrators issued for an organization."""
    p = db.table_prefix
    with closing(_connect(db)) as c:
        ids = [r[0] for r in c.execute(f"""SELECT id FROM {p}access_keys WHERE organization_id=?
            AND origin IN ('org_admin','system_admin') ORDER BY created_at DESC, id DESC""", (organization_id,))]
    return [describe(db, i) for i in ids]


def owned_by(db, owner_user_id: int, origin: str = "teacher"):
    p = db.table_prefix
    with closing(_connect(db)) as c:
        ids = [r[0] for r in c.execute(f"SELECT id FROM {p}access_keys WHERE owner_user_id=? AND origin=? ORDER BY created_at DESC, id DESC",
                                       (owner_user_id, origin))]
    return [describe(db, i) for i in ids]


def revoke(db, key_id: int, *, owner_user_id: Optional[int] = None, by: Optional[int] = None,
           origin: Optional[str] = None) -> bool:
    """Apply owner and key type restrictions in the same update."""
    p = db.table_prefix
    with closing(_connect(db)) as c, c:
        clause, params = ("AND owner_user_id=?", (owner_user_id,)) if owner_user_id is not None else ("", ())
        if origin is not None:
            clause += " AND origin=?"
            params += (origin,)
        changed = c.execute(f"""UPDATE {p}access_keys SET status='revoked', revoked_at=?, revoked_by=?
            WHERE id=? AND status='active' AND origin IN ('teacher','org_admin','system_admin') {clause}""",
            (_now(), by, key_id, *params)).rowcount
    return changed > 0


# ------------------------------------------------------------------------------- the calls

class Call:
    """One line of the call log: written when the call starts, closed once when it ends."""

    def __init__(self, db, key: Key, kind: str, assistant_id: Optional[int] = None,
                 organization_id: Optional[int] = None, conversation_id: Optional[str] = None):
        self.db = db
        p = db.table_prefix
        with closing(db.get_connection()) as c, c:
            self.id = c.execute(f"""INSERT INTO {p}call_log (key_id, kind, assistant_id, organization_id, conversation_id,
                started_at, outcome) VALUES (?,?,?,?,?,?,'started')""",
                (key.id, kind, assistant_id, organization_id if organization_id is not None else key.organization_id,
                 conversation_id, _now())).lastrowid
        self.closed = False

    def note(self, **fields):
        """Fill in what is known while the call runs (organization, model, provider)."""
        allowed = {k: v for k, v in fields.items() if k in ("organization_id", "model", "provider", "conversation_id")}
        if not allowed:
            return
        p = self.db.table_prefix
        try:
            with closing(self.db.get_connection()) as c, c:
                c.execute(f"UPDATE {p}call_log SET {', '.join(k + '=?' for k in allowed)} WHERE id=?",
                          (*allowed.values(), self.id))
        except Exception as problem:
            logger.error(f"Could not complete call record {self.id}: {problem}")

    def finish(self, outcome: str, *, detail: Optional[str] = None, usage: Optional[dict] = None,
               model: Optional[str] = None, provider: Optional[str] = None) -> bool:
        """Close the record once. Later closes do nothing, so every exit path may call it."""
        if self.closed or outcome not in OUTCOMES or outcome == "started":
            return False
        usage = usage if isinstance(usage, dict) else {}
        prompt = _int(usage.get("prompt_tokens"))
        completion = _int(usage.get("completion_tokens"))
        total = _int(usage.get("total_tokens"))
        if not total and (prompt is not None or completion is not None):
            total = (prompt or 0) + (completion or 0)
        p = self.db.table_prefix
        try:
            with closing(self.db.get_connection()) as c, c:
                done = c.execute(f"""UPDATE {p}call_log SET outcome=?, finished_at=?, detail=?, prompt_tokens=?,
                    completion_tokens=?, total_tokens=?, model=COALESCE(?, model), provider=COALESCE(?, provider)
                    WHERE id=? AND outcome='started'""",
                    (outcome, _now(), (detail or None) and str(detail)[:200], prompt, completion, total, model, provider,
                     self.id)).rowcount
                if done and (prompt or completion):
                    c.execute(f"""UPDATE {p}call_log SET cost_usd = (
                        SELECT COALESCE(?,0) * mp.input_per_1m / 1000000.0 + COALESCE(?,0) * mp.output_per_1m / 1000000.0
                        FROM {p}model_pricing mp WHERE mp.model_name = {p}call_log.model AND mp.provider = {p}call_log.provider)
                        WHERE id=?""", (prompt, completion, self.id))
            self.closed = True
            return bool(done)
        except Exception as problem:
            logger.error(f"Could not close call record {self.id}: {problem}")
            return False


NOT_OPENED = "the key does not open this assistant"


def refuse(db, key: Key, assistant_id: int) -> None:
    """Record a chat call refused at the door because the key does not open the assistant."""
    Call(db, key, "chat", assistant_id=int(assistant_id)).finish("refused", detail=NOT_OPENED)


def _int(value):
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
