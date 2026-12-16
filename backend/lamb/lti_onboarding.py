"""Creator codes: self-service onboarding for instructors who arrive by LTI without a LAMB account.

Requirement in #467, build in #562. An organization admin creates a code. An instructor who
launches an activity from the LMS and has no LAMB Creator account enters it and becomes a
creator (never an admin) in that one organization.

Eligibility is the boundary. A code can be redeemed only from the page a verified launch
returned: that page carries a ticket, signed by LAMB, with the identity and the instructor
role the LMS asserted. The ticket lives fifteen minutes, serves one launch and one purpose.
Holding the code grants nothing; neither does a student launch, a setup or dashboard token,
or the organization's signup key, which belongs to the web sign-up form and is never accepted
here.
"""
import hashlib
import hmac
import secrets
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Dict, List, Optional

from lamb import auth as lamb_auth, lti_access, lti_accounts
from lamb.logging_config import get_logger
from lamb.lti13 import is_scoped

logger = get_logger(__name__, component="LTI")

TICKET_TYPE = "onboarding"
TICKET_LIFETIME = timedelta(minutes=15)
ATTEMPT_WINDOW_SECONDS = 15 * 60
# After a launch from the LMS, an instructor may move between the activity and LAMB Creator,
# add an organization and switch organization for this long (Marc, 14 November 2026: four hours).
ACTIVITY_SESSION_SECONDS = 4 * 3600
RETURN_TYPE = "return"
MAX_FAILED_ATTEMPTS = 5
# No 0/O and no 1/I: the code is read aloud and typed by hand.
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 12
PAGE_TEXT_LIMIT = 4000
LABEL_LIMIT = 120
CONFIG_KEY = "lti_onboarding"
DEFAULT_PAGE_TEXT = (
    "Your institution lets teachers create their own LAMB Creator account with a creator code.\n"
    "If you have a code, enter it below. If you do not, ask the person who manages LAMB at your "
    "institution for one."
)

MESSAGES = {
    "invalid": "That code is not valid. Check it and try again.",
    "disabled": "This code is no longer active.",
    "expired": "This code has expired.",
    "used_up": "This code has reached its limit of uses.",
    "rate_limited": "Too many attempts. Wait a few minutes, then open the activity from your LMS again.",
    "not_allowed": "This code belongs to an organization that your LMS is not connected to.",
    "account_disabled": "Your LAMB account in this organization is disabled.",
    "already_member": "You already have an account in this organization. Go back and choose it.",
    "other_lms": "An account for this LMS user already exists in this organization, obtained from another LMS. Ask your LAMB administrator.",
    "failed": "The account could not be created. Open the activity from your LMS again, or contact your LAMB administrator.",
    "replayed": "This launch has already been used. Open the activity from your LMS again.",
}
# Outcomes that tell the instructor to talk to someone: the organization's own text follows them.
SHOW_ORGANIZATION_TEXT = {"disabled", "expired", "used_up", "not_allowed", "account_disabled", "other_lms"}


def migrate(cursor, prefix):
    for sql in (
        '''CREATE TABLE IF NOT EXISTS {p}lti_creator_codes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, organization_id INTEGER NOT NULL,
            code_hash TEXT NOT NULL UNIQUE, hint TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1, expires_at INTEGER, max_uses INTEGER,
            use_count INTEGER NOT NULL DEFAULT 0, created_by INTEGER,
            created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
            FOREIGN KEY(organization_id) REFERENCES {p}organizations(id))''',
        '''CREATE INDEX IF NOT EXISTS {p}lti_creator_codes_org ON {p}lti_creator_codes(organization_id)''',
        '''CREATE TABLE IF NOT EXISTS {p}lti_creator_code_redemptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, code_id INTEGER NOT NULL,
            creator_user_id INTEGER NOT NULL, identity_hash TEXT NOT NULL,
            launch_id TEXT NOT NULL UNIQUE, protocol TEXT NOT NULL, redeemed_at INTEGER NOT NULL,
            lms_instance TEXT NOT NULL DEFAULT '', lms_email TEXT NOT NULL DEFAULT '',
            FOREIGN KEY(code_id) REFERENCES {p}lti_creator_codes(id))''',
        '''CREATE TABLE IF NOT EXISTS {p}lti_onboarding_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, identity_hash TEXT NOT NULL,
            launch_id TEXT NOT NULL, outcome TEXT NOT NULL, attempted_at INTEGER NOT NULL)''',
        '''CREATE INDEX IF NOT EXISTS {p}lti_onboarding_attempts_identity
            ON {p}lti_onboarding_attempts(identity_hash, attempted_at)''',
    ):
        cursor.execute(sql.format(p=prefix))
    # Databases that ran an earlier build of this migration lack the two identity columns.
    columns = {row[1] for row in cursor.execute(f"PRAGMA table_info({prefix}lti_creator_code_redemptions)").fetchall()}
    for column in ("lms_instance", "lms_email"):
        if column not in columns:
            cursor.execute(f"ALTER TABLE {prefix}lti_creator_code_redemptions ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")


# ---------------------------------------------------------------------------
# Codes
# ---------------------------------------------------------------------------

def normalize(code: str) -> str:
    """What the instructor typed, without spaces, hyphens or case."""
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


def _hash(code: str) -> str:
    return hmac.new(lamb_auth._get_jwt_secret().encode(), normalize(code).encode(), hashlib.sha256).hexdigest()


def _new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(raw[i:i + 4] for i in range(0, CODE_LENGTH, 4))


def _status(row: Dict[str, Any], now: Optional[int] = None) -> str:
    now = now or int(time.time())
    if not row["enabled"]:
        return "disabled"
    if row["expires_at"] is not None and row["expires_at"] <= now:
        return "expired"
    if row["max_uses"] is not None and row["use_count"] >= row["max_uses"]:
        return "used_up"
    return "active"


def _public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": row["id"], "label": row["label"], "hint": row["hint"], "enabled": bool(row["enabled"]),
            "expires_at": row["expires_at"], "max_uses": row["max_uses"], "use_count": row["use_count"],
            "created_at": row["created_at"], "status": _status(row)}


def _rows(db, sql: str, params=()) -> List[Dict[str, Any]]:
    connection = db.get_connection()
    try:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(sql.format(p=db.table_prefix), params).fetchall()]
    finally:
        connection.close()


def _write(db, sql: str, params=()) -> sqlite3.Cursor:
    connection = db.get_connection()
    try:
        with connection:
            return connection.execute(sql.format(p=db.table_prefix), params)
    finally:
        connection.close()


def create_code(db, organization_id: int, label: str = "", expires_at: Optional[int] = None,
                max_uses: Optional[int] = None, created_by: Optional[int] = None) -> Dict[str, Any]:
    """Create a code for one organization. The clear value is returned once and never stored."""
    organization = db.get_organization_by_id(organization_id)
    if not organization:
        raise ValueError("Organization not found")
    # The system organization may have codes: it can be the only organization of a small
    # installation (Marc, 18 November 2026). Its members by code are plain users.
    if organization.get("status") == "suspended":
        raise ValueError("This organization is suspended.")
    now = int(time.time())
    if expires_at is not None and int(expires_at) <= now:
        raise ValueError("The expiry date must be in the future")
    if max_uses is not None and int(max_uses) < 1:
        raise ValueError("The use limit must be at least 1")
    code = _new_code()
    cursor = _write(db, '''INSERT INTO {p}lti_creator_codes
        (organization_id, code_hash, hint, label, enabled, expires_at, max_uses, use_count, created_by, created_at, updated_at)
        VALUES (?,?,?,?,1,?,?,0,?,?,?)''',
        (organization_id, _hash(code), code[-4:], (label or "").strip()[:LABEL_LIMIT],
         int(expires_at) if expires_at is not None else None, int(max_uses) if max_uses is not None else None,
         created_by, now, now))
    logger.info(f"Creator code {cursor.lastrowid} created for organization {organization_id}")
    row = _rows(db, "SELECT * FROM {p}lti_creator_codes WHERE id=?", (cursor.lastrowid,))[0]
    return {**_public(row), "code": code}


def list_codes(db, organization_id: int) -> List[Dict[str, Any]]:
    return [_public(row) for row in _rows(
        db, "SELECT * FROM {p}lti_creator_codes WHERE organization_id=? ORDER BY created_at DESC, id DESC",
        (organization_id,))]


def set_enabled(db, organization_id: int, code_id: int, enabled: bool) -> Optional[Dict[str, Any]]:
    """Enable or disable a code of this organization. None when the code is not this organization's."""
    cursor = _write(db, "UPDATE {p}lti_creator_codes SET enabled=?, updated_at=? WHERE id=? AND organization_id=?",
                    (1 if enabled else 0, int(time.time()), code_id, organization_id))
    if cursor.rowcount != 1:
        return None
    logger.info(f"Creator code {code_id} {'enabled' if enabled else 'disabled'} in organization {organization_id}")
    return _public(_rows(db, "SELECT * FROM {p}lti_creator_codes WHERE id=?", (code_id,))[0])


# ---------------------------------------------------------------------------
# The page text an institution writes
# ---------------------------------------------------------------------------

def own_page_text(organization: Optional[Dict[str, Any]]) -> str:
    config = (organization or {}).get("config") or {}
    return str((config.get(CONFIG_KEY) or {}).get("page_text") or "").strip()


def page_text(db, organization_ids=()) -> str:
    """Text shown to an instructor with no account.

    The organization's own text when the launch points at exactly one organization, else the
    system organization's (the deployment's), else the text that ships with LAMB.
    """
    if len(organization_ids) == 1:
        text = own_page_text(db.get_organization_by_id(organization_ids[0]))
        if text:
            return text
    system = db.get_organization_by_slug("lamb") if hasattr(db, "get_organization_by_slug") else None
    return own_page_text(system) or DEFAULT_PAGE_TEXT


def set_page_text(db, organization: Dict[str, Any], text: str) -> str:
    text = str(text or "").strip()
    if len(text) > PAGE_TEXT_LIMIT:
        raise ValueError(f"The text is longer than {PAGE_TEXT_LIMIT} characters")
    config = dict(organization.get("config") or {})
    if text:
        config[CONFIG_KEY] = {**(config.get(CONFIG_KEY) or {}), "page_text": text}
    else:
        config.pop(CONFIG_KEY, None)
    if not db.update_organization_config(organization["id"], config):
        raise ValueError("The text could not be saved")
    return text


# ---------------------------------------------------------------------------
# The ticket a verified instructor launch hands to its own page
# ---------------------------------------------------------------------------

def issue_ticket(*, lms_user_id: str, lms_email: str, display_name: str, resource_link_id: str,
                 context_id: str = "", context_title: str = "", protocol: str, lms_instance: str = "",
                 username: str = "", launched_at: Optional[int] = None) -> str:
    """Sign what the LMS asserted in this launch. Call only after the launch was verified
    and only for a launch that carries the instructor role."""
    return lamb_auth.create_token({
        "lti_type": TICKET_TYPE,
        "lti_instructor": True,
        "lti_protocol": protocol,
        "lti_launch_id": secrets.token_hex(16),
        "lti_lms_user_id": lms_user_id,
        "lti_lms_email": lms_email or "",
        "lti_lms_instance": lms_instance or "",
        "lti_launched_at": int(launched_at or time.time()),
        "lti_username": username or "",
        "lti_display_name": display_name or "",
        "lti_resource_link_id": resource_link_id,
        "lti_context_id": context_id or "",
        "lti_context_title": context_title or "",
    }, expires_delta=TICKET_LIFETIME)


def read_ticket(token: str) -> Optional[Dict[str, Any]]:
    payload = lamb_auth.decode_token(token) if token else None
    if not payload or payload.get("lti_type") != TICKET_TYPE or payload.get("lti_instructor") is not True:
        return None
    if not payload.get("lti_lms_user_id") or not payload.get("lti_launch_id") or not payload.get("lti_resource_link_id"):
        return None
    if payload.get("lti_protocol") not in ("1.1", "1.3"):
        return None
    # An LTI 1.3 launch carries the handle of its registration as its instance; an LTI 1.1
    # launch never does. The user is the LMS's own identifier in both.
    if is_scoped(payload.get("lti_lms_instance")) != (payload["lti_protocol"] == "1.3") or is_scoped(payload["lti_lms_user_id"]):
        return None
    return payload


def allowed_organizations(db, ticket: Dict[str, Any]) -> Optional[List[int]]:
    """Organizations this launch may enter: those of its LTI 1.3 registration, or None (any) for LTI 1.1."""
    registration = lti_access.registration_of(db, ticket.get("lti_lms_instance"))
    return None if registration is None else list(registration["organization_ids"])


# ---------------------------------------------------------------------------
# Who a launch is
# ---------------------------------------------------------------------------

def _identity(lms_user_id: str) -> str:
    """The key of an LMS user in the records of codes and attempts. A person is the same on
    LTI 1.1 and on LTI 1.3 (#579); the "1.1:" inside is how these keys were first written."""
    return hashlib.sha256(f"1.1:{lms_user_id}".encode()).hexdigest()


def instances_of(db, lms_user_id: str) -> Dict[int, set]:
    """For an LMS user id: the LMS installations each account was obtained from with a creator
    code, {creator_user_id: {instance, ...}}. An account that is not there was not obtained
    with a code."""
    obtained: Dict[int, set] = {}
    for row in _rows(db, "SELECT creator_user_id, lms_instance FROM {p}lti_creator_code_redemptions WHERE identity_hash=?",
                     (_identity(lms_user_id),)):
        obtained.setdefault(row["creator_user_id"], set()).add(row["lms_instance"])
    return obtained


def accounts_of_instance(db, accounts: List[Dict[str, Any]], lms_user_id: str, lms_instance: str) -> List[Dict[str, Any]]:
    """Of the LTI creator accounts tied to an LMS user id, those a launch from this LMS
    installation may act as (Marc, 15 November 2026: identity is the organization, the LMS
    user and the LMS instance, never the email), on LTI 1.1 and on LTI 1.3 alike (#579).

    A user id is only that LMS's own number: an account obtained with a creator code belongs
    to the installation it was obtained from. An account made by the organization's own LTI
    Creator tool carries no record of an installation and is recognised by the user id. The
    installation is compared as the LMS names itself. An account of an organization this
    launch may not enter is left out: on LTI 1.3 the organizations of the registration, on
    LTI 1.1 the whitelist and the organization lock where an administrator enabled them.
    ValueError when the registration of an LTI 1.3 session is no longer enabled.
    """
    from lamb.lti13.store import installation_of
    here = installation_of(lms_instance, db)
    obtained = instances_of(db, lms_user_id)
    return [account for account in accounts
            if lti_access.organization_allowed(db, account["organization_id"], lms_instance)
            and (account["id"] not in obtained
                 or any(lti_access.same_instance(v, here) for v in obtained[account["id"]]))]


# ---------------------------------------------------------------------------
# Redemption
# ---------------------------------------------------------------------------

@dataclass
class Redemption:
    ok: bool
    reason: str = ""
    creator_user: Optional[Dict[str, Any]] = None
    organization: Optional[Dict[str, Any]] = None
    first_account: bool = False   # the person had no LAMB account before this code

    @property
    def message(self) -> str:
        return MESSAGES.get(self.reason, MESSAGES["failed"])


def _identity_hash(ticket: Dict[str, Any]) -> str:
    return _identity(ticket['lti_lms_user_id'])


def _instance(claims: Dict[str, Any]) -> str:
    return str(claims.get("lti_lms_instance") or "").strip()


def _email(claims: Dict[str, Any]) -> str:
    return str(claims.get("lti_lms_email") or "").strip().lower()


def _generated_email(organization: Dict[str, Any], lms_user_id: str) -> str:
    # Same address the LMS-to-Creator entry gives the same person in the same organization.
    from lamb.lti_creator_router import sanitize_lti_user_id
    return f"lti_creator_{organization['slug']}_{sanitize_lti_user_id(lms_user_id)}@lamb-lti.local"


def redeem(db, manager, ticket: Dict[str, Any], code: str) -> Redemption:
    """An instructor spends a use only when the member, identity and receipt all commit."""
    try:
        connection = db.get_connection()
        if connection is None:
            return Redemption(False, "failed")
        with closing(connection), connection:
            connection.row_factory = sqlite3.Row
            # Reserve the write before reading membership. This also serializes two
            # different launches of one person, even with an unlimited code.
            connection.execute("BEGIN IMMEDIATE")
            result = _redeem_locked(db, manager, ticket, code, connection)
        if result.ok:
            logger.info("Creator code redeemed for account %s", result.creator_user["id"])
        return result
    except sqlite3.Error:
        # Neither the code nor a database message belongs in a log or in the reply.
        logger.error("Could not save an instructor's Creator account")
        return Redemption(False, "failed")


def _redeem_locked(db, manager, ticket, code, connection) -> Redemption:
    p = db.table_prefix
    now = int(time.time())
    identity = _identity_hash(ticket)
    launch = ticket["lti_launch_id"]

    def record(outcome):
        lti_accounts.insert(connection, f"""INSERT INTO {p}lti_onboarding_attempts
            (identity_hash, launch_id, outcome, attempted_at) VALUES (?,?,?,?)""",
            (identity, launch, outcome, now))

    def refuse(reason, org=None):
        record(reason)
        logger.warning("Creator code refused (%s) for launch identity %s", reason, identity[:12])
        return Redemption(False, reason, organization=org)

    failed, = connection.execute(f"""SELECT COUNT(*) FROM {p}lti_onboarding_attempts
        WHERE identity_hash=? AND attempted_at>? AND outcome NOT IN ('ok','claimed')""",
        (identity, now - ATTEMPT_WINDOW_SECONDS)).fetchone()
    if failed >= MAX_FAILED_ATTEMPTS:
        logger.warning("Creator code attempts limited for launch identity %s", identity[:12])
        return Redemption(False, "rate_limited")
    if not normalize(code):
        return refuse("invalid")
    row = connection.execute(f"SELECT * FROM {p}lti_creator_codes WHERE code_hash=?", (_hash(code),)).fetchone()
    if not row:
        return refuse("invalid")
    org_id = row["organization_id"]
    organization = db.get_organization_by_id(org_id)
    if not organization:
        return refuse("invalid")
    status = _status(row, now)
    if status != "active":
        return refuse(status, organization)

    lms_user_id = ticket["lti_lms_user_id"]
    try:
        # Policy reads finish before the first write. LTI 1.3 also checks the
        # organizations of the registration and the instance of the launch.
        from lamb.lti13.store import installation_of
        lti_access.require_organization(db, organization, _instance(ticket))
        installation = installation_of(_instance(ticket), db)
        known = manager.identify_instructor(lms_user_id=lms_user_id, lms_instance=_instance(ticket))
    except ValueError:
        return refuse("not_allowed", organization)

    existing = connection.execute(f"""SELECT id, enabled, auth_provider FROM {p}Creator_users
        WHERE organization_id=? AND lti_user_id=?""", (org_id, lms_user_id)).fetchone()
    if existing and existing["auth_provider"] != "lti_creator":
        return refuse("not_allowed", organization)
    if existing and not existing["enabled"]:
        return refuse("account_disabled", organization)
    if any(account["organization_id"] == org_id for account in known):
        return refuse("already_member", organization)
    if existing and instances_of(db, lms_user_id).get(existing["id"]):
        return refuse("other_lms", organization)

    # Respect earlier claims as well as recorded redemptions. No claim outlives
    # a failed transaction, so retrying the signed form is safe.
    if connection.execute(f"""SELECT 1 FROM {p}lti_onboarding_attempts WHERE launch_id=? AND outcome='claimed'
          UNION ALL SELECT 1 FROM {p}lti_creator_code_redemptions WHERE launch_id=? LIMIT 1""",
          (launch, launch)).fetchone():
        return refuse("replayed")
    record("claimed")
    if existing:
        # Older LTI Creator users need only the link. They cost no new use.
        creator_id = existing["id"]
    else:
        taken = connection.execute(f"""UPDATE {p}lti_creator_codes SET use_count=use_count+1, updated_at=?
            WHERE id=? AND enabled=1 AND (expires_at IS NULL OR expires_at>?)
              AND (max_uses IS NULL OR use_count<max_uses)""", (now, row["id"], now))
        if taken.rowcount != 1:
            raise sqlite3.IntegrityError("Creator code was not updated")
        creator_id = lti_accounts.create_member(connection, p, org_id, lms_user_id,
            _generated_email(organization, lms_user_id), ticket.get("lti_display_name") or "LTI User", now)
    lti_accounts.link(connection, p, lms_user_id, creator_id, ticket.get("lti_lms_email") or None, now)
    lti_accounts.insert(connection, f"""INSERT INTO {p}lti_creator_code_redemptions
        (code_id, creator_user_id, identity_hash, launch_id, protocol, redeemed_at, lms_instance, lms_email)
        VALUES (?,?,?,?,?,?,?,?)""",
        (row["id"], creator_id, identity, launch, ticket["lti_protocol"], now, installation, _email(ticket)))
    record("ok")
    creator = connection.execute(f"SELECT id, organization_id, user_email, user_name FROM {p}Creator_users WHERE id=?",
                                 (creator_id,)).fetchone()
    return Redemption(True, "ok", creator_user=dict(creator), organization=organization, first_account=not known)


# ---------------------------------------------------------------------------
# Between the activity and LAMB Creator
# ---------------------------------------------------------------------------

def launched_at(claims: Dict[str, Any]) -> Optional[int]:
    """When the LMS launch behind these claims happened (carried from token to token), else when the token was issued."""
    value = claims.get("lti_launched_at") or claims.get("iat")
    return int(value) if isinstance(value, (int, float)) else None


def within_session(claims: Dict[str, Any]) -> bool:
    start = launched_at(claims)
    return start is not None and 0 <= time.time() - start <= ACTIVITY_SESSION_SECONDS


def grading_creator_access(activity, claims):
    """Only a recent instructor launch into this assessment can open Creator from grading.

    A seven-day grading token, a learner's upload token, or an activity entered from
    the Creator catalogue does not by itself establish an LMS Creator session.
    """
    return bool(activity and activity.get("activity_type") == "file_evaluation"
                and activity.get("status") == "active"
                and activity["id"] == claims.get("lti_activity_id")
                and activity["resource_link_id"] == claims.get("lti_resource_link_id")
                and "activity_creator_id" not in claims
                and claims.get("lti_lms_user_id") and claims.get("lti_launched_at")
                and (claims.get("lti_type") == "dashboard"
                     or (claims.get("lti_type") == "file_eval" and claims.get("is_instructor") is True))
                and within_session(claims))


def creator_access(db, manager, claims: Dict[str, Any]) -> List[Dict[str, Any]]:
    """LTI creator accounts this instructor may enter LAMB Creator as, or switch to.

    An LTI creator has no password and enters LAMB only through the LMS (Marc, 14 November
    2026). Offered: every account the launch identifies (LtiActivityManager.identify_instructor:
    the LMS user and the LMS installation), within four hours of the launch, whatever
    email the launch carries: the same LMS user enters any of their organizations (Marc,
    15 November 2026). `claims`: a setup, dashboard or return token, or the identity kept in a
    Creator session. Regular creators sign in on the login page and are never offered here.
    """
    if not within_session(claims):
        return []
    lms_user_id = claims.get("lti_lms_user_id") or ""
    if not lms_user_id:
        return []
    try:
        identified = manager.identify_instructor(lms_user_id=lms_user_id, lms_instance=_instance(claims))
    except ValueError:
        return []
    accounts = []
    for account in identified:
        organization = db.get_organization_by_id(account["organization_id"]) or {}
        accounts.append({"creator_user_id": account["id"], "organization_id": account["organization_id"],
                         "organization_name": organization.get("name") or "",
                         "user_name": account.get("user_name") or account.get("name") or ""})
    return sorted(accounts, key=lambda a: (a["organization_name"].lower(), a["creator_user_id"]))


def creator_session(db, manager, claims: Dict[str, Any], creator_user_id: int) -> Optional[str]:
    """A LAMB Creator session for one of the accounts creator_access() offers, or None.

    The session remembers the LMS identity and the time of the launch, so that the person can
    switch organization from inside LAMB Creator for the rest of the four hours.
    """
    if not any(account["creator_user_id"] == creator_user_id for account in creator_access(db, manager, claims)):
        logger.warning(f"Creator entry refused for creator user {creator_user_id}")
        return None
    user = db.get_creator_user_by_id(creator_user_id)
    logger.info(f"Creator entry from the LMS: creator user {creator_user_id}")
    return lamb_auth.create_token({
        "sub": str(creator_user_id), "email": user.get("user_email") or user.get("email"), "role": user.get("role") or "user",
        "lti_identity": {"lms_user_id": claims.get("lti_lms_user_id"), "lms_email": _email(claims),
                         "lms_instance": _instance(claims), "launched_at": launched_at(claims)}})


def session_identity(session: Dict[str, Any]) -> Dict[str, Any]:
    """The launch claims a Creator session carries, in the shape creator_access() reads; {} for a session
    that did not come from the LMS."""
    identity = session.get("lti_identity") if isinstance(session, dict) else None
    if not isinstance(identity, dict) or not identity.get("lms_user_id"):
        return {}
    return {"lti_lms_user_id": identity.get("lms_user_id"), "lti_lms_email": identity.get("lms_email") or "",
            "lti_lms_instance": identity.get("lms_instance") or "", "lti_launched_at": identity.get("launched_at")}


RETURN_CLAIMS = ("lti_resource_link_id", "lti_context_id", "lti_context_title", "lti_lms_user_id", "lti_lms_email",
                 "lti_lms_instance", "lti_username", "lti_display_name")


def issue_return(claims: Dict[str, Any]) -> str:
    """The way back to the activity a person came from, for the rest of the four hours. LAMB Creator
    keeps it per browser tab: another activity opened in another tab has its own."""
    start = launched_at(claims) or int(time.time())
    remaining = max(1, start + ACTIVITY_SESSION_SECONDS - int(time.time()))
    return lamb_auth.create_token({"lti_type": RETURN_TYPE, "lti_launched_at": start,
                                   **{key: claims.get(key) or "" for key in RETURN_CLAIMS}},
                                  expires_delta=timedelta(seconds=remaining))


def read_return(token: str) -> Optional[Dict[str, Any]]:
    payload = lamb_auth.decode_token(token) if token else None
    if not payload or payload.get("lti_type") != RETURN_TYPE or not within_session(payload):
        return None
    if not payload.get("lti_resource_link_id") or not payload.get("lti_lms_user_id"):
        return None
    return payload
