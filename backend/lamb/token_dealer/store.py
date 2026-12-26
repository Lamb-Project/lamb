"""LAMB-side records of token-dealer: activities, student keys and the state last applied to the
proxy. Lives in LAMB's own database (migration 33); write rate is low (configuration, issuance,
boundaries). Usage does not live here: see ledger.py.

Works with any object that has get_connection() and table_prefix (LambDatabaseManager in
production, a small stand-in in tests).
"""
import fcntl
import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from functools import cached_property
from pathlib import Path
from threading import Lock, local

from . import schedule as timetable

ACTIVITY_FIELDS = ('resource_link_id', 'organization_id', 'context_id', 'context_title', 'activity_name',
                   'owner_email', 'owner_name', 'models_json', 'pool_tokens', 'slot_tokens', 'total_tokens',
                   'schedule_json', 'override', 'status', 'proxy_team_id')
KEY_STATUSES = ('active', 'blocked', 'revoked')
RESTORED = 'instructor:restored'
_SYNC_LOCKS = tuple(Lock() for _ in range(256))


class KeyChanged(ValueError):
    """The student or teacher changed this key while a replacement was being prepared."""


def needs_restoration(key):
    """Only the latest key for a student in one activity determines access."""
    return bool(key and key['status'] == 'revoked' and key['status_reason'] == 'instructor')


def _controls(raw_schedule, raw_models, override, system_zone=None):
    """Parse once per class for the batch, then again before a gateway change."""
    try:
        schedule = json.loads(raw_schedule)
        if system_zone:
            schedule['timezone'] = system_zone
        minutes = schedule.pop('slot_minutes', None)
        if minutes is not None and (type(minutes) is not int or minutes <= 0):
            raise ValueError
        timetable.validate(schedule, minutes or 1)
        models = json.loads(raw_models)
        if (override not in timetable.OVERRIDES or not isinstance(models, list)
                or not models or not all(isinstance(item, str) and item.strip() for item in models)):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        # Do not infer an always-open class from unreadable controls.
        return dict(status='unavailable', invalid_controls=True, schedule={}, models=[], slot_minutes=None)
    return dict(schedule=schedule, models=models, slot_minutes=minutes)


class TokenDealerStore:
    def __init__(self, db, *, require_lti=False):
        self.db = db
        self.tp = db.table_prefix
        self.require_lti = require_lti
        self._holding = local()

    def _conn(self):
        c = self.db.get_connection()
        c.row_factory = sqlite3.Row
        return c

    @cached_property
    def _sync_directory(self):
        with closing(self._conn()) as c:
            database = c.execute("PRAGMA database_list").fetchone()[2]
        directory = Path(database).resolve().parent / '.token-dealer-locks'
        directory.mkdir(mode=0o700, exist_ok=True)
        return directory

    @contextmanager
    def key_sync(self, key_id):
        """Serialize gateway writes across the web processes and the timetable worker.

        Keep a bounded set of locks next to the shared SQLite database. Closing
        the file releases the lock, including on process exit. Never hold a
        database transaction open while waiting for the gateway.
        """
        stripe = key_id % len(_SYNC_LOCKS)
        # Recovery from a failed replacement re-applies the controls for
        # the same key on this thread while the original lock is still held.
        held = getattr(self._holding, 'stripes', frozenset())
        if stripe in held:
            yield
            return
        with _SYNC_LOCKS[stripe], (self._sync_directory / f'{stripe}.lock').open('a') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self._holding.stripes = held | {stripe}
            try:
                yield
            finally:
                self._holding.stripes = held

    @property
    def _active(self):
        """SQL for an activity aliased as a. Standalone stores have no course table."""
        if not self.require_lti:
            return "a.status='active'"
        return ("a.status='active' AND EXISTS ("
                f"SELECT 1 FROM {self.tp}lti_activities l WHERE l.resource_link_id=a.resource_link_id "
                "AND l.organization_id=a.organization_id AND l.activity_type='llm_access' AND l.status='active')")

    def sync_target(self, key_id):
        """Read the current controls and the last reply together, under key_sync."""
        with closing(self._conn()) as c:
            row = c.execute(
                f"SELECT a.*, ({self._active}) AS available, k.status AS key_status, k.proxy_token, k.expires_at, s.applied, "
                f"p.desired AS policy_revision FROM {self.tp}token_dealer_keys k "
                f"JOIN {self.tp}token_dealer_activities a ON a.id=k.activity_id "
                f"LEFT JOIN {self.tp}token_dealer_sync_state s ON s.object='key:' || k.id "
                f"LEFT JOIN {self.tp}token_dealer_sync_state p ON p.object='policy:' || k.id "
                "AND p.desired IS NOT p.applied "
                "WHERE k.id=? AND k.status IN ('active', 'blocked') "
                "AND COALESCE(k.status_reason,'') NOT LIKE 'revoking:%'", (key_id,)).fetchone()
        if row is None:
            return None
        activity = dict(row)
        if not activity.pop('available'):
            activity['status'] = 'unavailable'
        activity.update(_controls(activity.pop('schedule_json'), activity.pop('models_json'), activity['override'], self._zone()))
        return activity

    def start_transition(self, obj, desired):
        """A lost reply or a restart leaves the previous gateway state uncertain."""
        with closing(self._conn()) as c, c:
            c.execute(f"INSERT INTO {self.tp}token_dealer_sync_state (object, desired) VALUES (?, ?) "
                      "ON CONFLICT(object) DO UPDATE SET desired=excluded.desired, applied=NULL, applied_at=NULL",
                      (obj, desired))

    def _zone(self):
        from lamb.system_time import zone_name
        return zone_name(self.db) if self.require_lti else None

    def _activity(self, row):
        if row is None:
            return None
        a = dict(row)
        controls = _controls(a.pop('schedule_json'), a.pop('models_json'), a['override'], self._zone())
        # The owner must still be able to repair an active class. Retain the
        # actual lifecycle status for management and allowance accounting.
        controls.pop('status', None)
        a.update(controls)
        return a

    # ── activities ─────────────────────────────────────────────────────
    def create_activity(self, **f):
        f = dict(f)
        f['models_json'] = json.dumps(f.pop('models', []))
        f['schedule_json'] = json.dumps(f.pop('schedule', {}))
        f.setdefault('override', 'auto')
        f.setdefault('status', 'active')
        cols = [k for k in ACTIVITY_FIELDS if k in f]
        now = int(time.time())
        with closing(self._conn()) as c, c:
            cur = c.execute(f"INSERT INTO {self.tp}token_dealer_activities ({', '.join(cols)}, created_at, updated_at) "
                            f"VALUES ({', '.join('?' for _ in cols)}, ?, ?)", [f[k] for k in cols] + [now, now])
            return cur.lastrowid

    def update_activity(self, activity_id, *, sync_key_policy=False, repair_controls=False, expected_models=None, **f):
        f = dict(f)
        if 'models' in f:
            f['models_json'] = json.dumps(f.pop('models'))
        if 'schedule' in f:
            f['schedule_json'] = json.dumps(f.pop('schedule'))
        cols = [k for k in ACTIVITY_FIELDS if k in f]
        if not cols:
            return
        with closing(self._conn()) as c, c:
            changes = [k + ' = ?' for k in cols]
            if repair_controls:
                # The form explicitly asks for hours again. Honour any
                # manual closure, including one made while the owner saved.
                changes.append("override = CASE WHEN override='open' THEN 'auto' ELSE override END")
            if expected_models is not None:
                c.execute('BEGIN IMMEDIATE')
                row = c.execute(f"SELECT models_json FROM {self.tp}token_dealer_activities WHERE id=?",
                                (activity_id,)).fetchone()
                if not row or json.loads(row[0]) != expected_models:
                    raise KeyChanged('The instructor changed models while the gateway was updating')
            c.execute(f"UPDATE {self.tp}token_dealer_activities SET {', '.join(changes)}, updated_at = ? "
                      f"WHERE id = ?", [f[k] for k in cols] + [int(time.time()), activity_id])
            if sync_key_policy:
                # The changed activity and the work needed for each existing
                # key become visible in the same commit, even after a crash.
                revision = secrets.token_hex(16)
                c.execute(f"INSERT INTO {self.tp}token_dealer_sync_state (object, desired) "
                          f"SELECT 'policy:' || id, ? FROM {self.tp}token_dealer_keys "
                          "WHERE activity_id=? AND status IN ('active', 'blocked') "
                          "ON CONFLICT(object) DO UPDATE SET desired=excluded.desired",
                          (revision, activity_id))

    def pending_policies(self, activity_id):
        with closing(self._conn()) as c:
            return dict(c.execute(
                f"SELECT k.id, s.desired FROM {self.tp}token_dealer_keys k "
                f"JOIN {self.tp}token_dealer_sync_state s ON s.object='policy:' || k.id "
                "WHERE k.activity_id=? AND k.status IN ('active', 'blocked') "
                "AND s.desired IS NOT s.applied", (activity_id,)))

    def finish_policy(self, key_id, revision):
        """A delayed reply must never mark a newer edit delivered."""
        with closing(self._conn()) as c, c:
            obj = f'policy:{key_id}'
            hit = c.execute(
                f"UPDATE {self.tp}token_dealer_sync_state SET applied=desired, applied_at=?, "
                "last_error=NULL, last_error_at=NULL WHERE object=? AND desired=?",
                (int(time.time()), obj, revision))
            if hit.rowcount:
                return True
            # A stale request may have arrived after the current one. Reapply
            # the latest saved settings, even if they had already succeeded.
            c.execute(f"UPDATE {self.tp}token_dealer_sync_state SET applied=NULL WHERE object=?", (obj,))
            return False

    def get_activity(self, activity_id):
        with closing(self._conn()) as c:
            activity = self._activity(c.execute(
                f"SELECT a.*, ({self._active}) AS available FROM {self.tp}token_dealer_activities a WHERE a.id=?",
                (activity_id,)).fetchone())
        if activity and not activity.pop('available') and activity['status'] == 'active':
            activity['status'] = 'unavailable'
        return activity

    def get_activity_by_resource_link(self, resource_link_id):
        with closing(self._conn()) as c:
            return self._activity(c.execute(f"SELECT * FROM {self.tp}token_dealer_activities WHERE resource_link_id = ?",
                                            (resource_link_id,)).fetchone())

    def list_activities(self, organization_id=None, owner_email=None, status='active'):
        q, args = f"SELECT * FROM {self.tp}token_dealer_activities WHERE 1=1", []
        for col, v in (('organization_id', organization_id), ('owner_email', owner_email), ('status', status)):
            if v is not None:
                q += f" AND {col} = ?"
                args.append(v)
        with closing(self._conn()) as c:
            return [self._activity(r) for r in c.execute(q + " ORDER BY id", args).fetchall()]

    # ── keys ───────────────────────────────────────────────────────────
    def teacher_accounts(self, organization_id):
        """One allowance per configuring LMS instructor in this organization.

        Personal ownership identifies older links without a recorded setup actor.
        Keep unlinked legacy and standalone accounts on their stored billing address.
        The addresses of an account, latest activity first, find its individual allowance:
        the LMS may send a teacher's address in one activity and leave it out in another.
        """
        p = self.tp
        with closing(self._conn()) as c, c:
            c.execute("BEGIN")
            owners = {}
            if self.require_lti:
                owners = dict(c.execute(f"""SELECT a.resource_link_id, COALESCE(x.configured_by, u.identity_id)
                    FROM {p}lti_activities a
                    JOIN {p}lms_activities x ON x.activity_id=a.id AND x.organization_id=a.organization_id
                    LEFT JOIN {p}lti_creators u ON u.creator_user_id=x.owner_id AND u.organization_id=x.organization_id
                    WHERE a.organization_id=? AND a.activity_type='llm_access'""", (organization_id,)))
            accounts, addresses = {}, {}
            for aid, link, email, kid, retired in c.execute(f"""
                    SELECT a.id, a.resource_link_id, a.owner_email, k.id, k.revoked_at
                    FROM {p}token_dealer_activities a LEFT JOIN {p}token_dealer_keys k
                    ON k.activity_id=a.id AND k.organization_id=a.organization_id
                    WHERE a.organization_id=? ORDER BY a.id DESC""", (organization_id,)):
                owner = owners.get(link) or email.lower()
                owners[aid] = owner
                if email.lower() not in addresses.setdefault(owner, []):
                    addresses[owner].append(email.lower())
                if kid is not None:
                    accounts[aid, kid] = owner, retired
            return owners, accounts, addresses

    def report_catalog(self, organization_id):
        """One read transaction for activity ownership, course identity and optional rates.

        Keep student identities and key material out of administrator reports. Older
        activities without a verified LMS installation must be shown separately.
        """
        p = self.tp
        courses, prices, keys = {}, {}, {}
        with closing(self._conn()) as c, c:
            c.execute('BEGIN')
            activities = [self._activity(row) for row in c.execute(
                f"SELECT * FROM {p}token_dealer_activities WHERE organization_id=? ORDER BY id",
                (organization_id,))]
            for kid, aid, status in c.execute(
                    f"SELECT k.id,k.activity_id,k.status FROM {p}token_dealer_keys k "
                    f"JOIN {p}token_dealer_activities a ON a.id=k.activity_id "
                    "WHERE k.organization_id=? AND a.organization_id=?",
                    (organization_id, organization_id)):
                keys.setdefault(aid, {})[kid] = status
            columns = {row['name'] for row in c.execute(f"PRAGMA table_info({p}lti_activities)")}
            if {'lms_origin', 'lms_scope'} <= columns:
                for aid, origin, context, title in c.execute(
                        f"SELECT a.id,l.lms_origin,l.context_id,l.context_title FROM {p}lti_activities l "
                        f"JOIN {p}token_dealer_activities a ON a.resource_link_id=l.resource_link_id "
                        "WHERE l.organization_id=? AND a.organization_id=? AND l.activity_type='llm_access' "
                        "AND l.lms_scope<>'' AND l.lms_origin<>'' AND l.context_id<>''",
                        (organization_id, organization_id)):
                    courses[aid] = (origin, context, title)
            if c.execute(f"PRAGMA table_info({p}model_pricing)").fetchone():
                for model, inp, out in c.execute(
                        f"SELECT model_name,input_per_1m,output_per_1m FROM {p}model_pricing WHERE provider=?",
                        (f'token-dealer:{organization_id}',)):
                    prices[model] = (inp, out)
        return activities, keys, courses, prices

    def create_key(self, activity_id, organization_id, lms_user_id, user_ref, key_prefix, proxy_token,
                   user_email=None, user_name=None, expires_at=None, notice_version=None, *, replaces=None,
                   applied=None, slot_state=None, expected_latest_id=None):
        now = int(time.time())
        with closing(self._conn()) as c, c:
            # Swap the rows in a single transaction. A concurrent block, revoke or
            # second replacement must win over the stale request.
            c.execute('BEGIN IMMEDIATE')
            current = c.execute(
                f"SELECT a.schedule_json, a.models_json, a.override FROM {self.tp}token_dealer_activities a "
                f"WHERE a.id=? AND a.organization_id=? AND {self._active}", (activity_id, organization_id)
            ).fetchone()
            if not current or _controls(*current).get('invalid_controls'):
                raise KeyChanged('Access has changed. Open this activity again.')
            if replaces is not None:
                changed = c.execute(
                    f"UPDATE {self.tp}token_dealer_keys SET status='revoked', status_reason='rotated', revoked_at=? "
                    "WHERE id=? AND activity_id=? AND lms_user_id=? AND status='active' "
                    "AND COALESCE(status_reason, '') NOT LIKE 'revoking:%'",
                    (now, replaces, activity_id, lms_user_id))
                if not changed.rowcount:
                    raise KeyChanged('The key has changed. Open this activity again.')
                c.execute(f"INSERT OR REPLACE INTO {self.tp}token_dealer_sync_state (object, desired, applied, applied_at) "
                          f"VALUES (?, 'deleted', 'closed', ?)", (f'key:{replaces}', now))
            else:
                # The gateway call happens outside this transaction. A different request
                # could have issued and retired a key since we checked the allowance.
                latest = self._latest_key(c, activity_id, lms_user_id)
                latest_id = latest['id'] if latest else 0
                if needs_restoration(latest) or (expected_latest_id is not None and latest_id != expected_latest_id):
                    raise KeyChanged('Access has changed. Open this activity again.')
            cur = c.execute(
                f"INSERT INTO {self.tp}token_dealer_keys (activity_id, organization_id, lms_user_id, user_ref, "
                f"user_email, user_name, key_prefix, proxy_token, status, created_at, expires_at, "
                f"notice_version, notice_accepted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)",
                (activity_id, organization_id, lms_user_id, user_ref, user_email, user_name, key_prefix, proxy_token,
                 now, expires_at, notice_version, now if notice_version else None))
            if applied is not None:
                c.execute(f"INSERT INTO {self.tp}token_dealer_sync_state (object, desired, applied, applied_at) "
                          f"VALUES (?, ?, ?, ?)", (f'key:{cur.lastrowid}', applied, applied, now))
            if slot_state is not None:
                c.execute(f"INSERT INTO {self.tp}token_dealer_sync_state (object, desired, applied, applied_at) "
                          f"VALUES (?, ?, ?, ?)", (f'slot:{cur.lastrowid}', slot_state, slot_state, now))
            return cur.lastrowid

    def get_key(self, key_id):
        with closing(self._conn()) as c:
            r = c.execute(f"SELECT * FROM {self.tp}token_dealer_keys WHERE id = ?", (key_id,)).fetchone()
            return dict(r) if r else None

    def get_current_key(self, activity_id, lms_user_id):
        """The student's key in this activity that is not revoked, or None."""
        with closing(self._conn()) as c:
            r = c.execute(f"SELECT * FROM {self.tp}token_dealer_keys WHERE activity_id = ? AND lms_user_id = ? "
                          f"AND status != 'revoked' ORDER BY id DESC LIMIT 1", (activity_id, lms_user_id)).fetchone()
            return dict(r) if r else None

    def _latest_key(self, c, activity_id, lms_user_id):
        row = c.execute(f"SELECT * FROM {self.tp}token_dealer_keys WHERE activity_id=? AND lms_user_id=? "
                        "ORDER BY id DESC LIMIT 1", (activity_id, lms_user_id)).fetchone()
        return dict(row) if row else None

    def get_latest_key(self, activity_id, lms_user_id):
        """Include a retired key so a teacher's decision survives gateway deletion."""
        with closing(self._conn()) as c:
            return self._latest_key(c, activity_id, lms_user_id)

    def restore_access(self, activity_id, key_id):
        """Permit a new request only for this revocation. Never reactivate an old key."""
        with closing(self._conn()) as c, c:
            changed = c.execute(
                f"UPDATE {self.tp}token_dealer_keys AS k SET status_reason=? "
                "WHERE k.id=? AND k.activity_id=? AND k.status='revoked' AND k.status_reason='instructor' "
                f"AND NOT EXISTS (SELECT 1 FROM {self.tp}token_dealer_keys newer "
                "WHERE newer.activity_id=k.activity_id AND newer.lms_user_id=k.lms_user_id AND newer.id>k.id)",
                (RESTORED, key_id, activity_id))
            return changed.rowcount == 1

    def list_keys(self, activity_id=None, statuses=('active', 'blocked')):
        q, args = f"SELECT * FROM {self.tp}token_dealer_keys WHERE status IN ({', '.join('?' for _ in statuses)})", list(statuses)
        if activity_id is not None:
            q += " AND activity_id = ?"
            args.append(activity_id)
        with closing(self._conn()) as c:
            return [dict(r) for r in c.execute(q + " ORDER BY id", args).fetchall()]

    def begin_revocation(self, key_id, reason):
        """Mark this binding blocked before contacting the gateway. A worker can take over."""
        with closing(self._conn()) as c, c:
            c.execute(f"UPDATE {self.tp}token_dealer_keys SET status='blocked', status_reason=? "
                      "WHERE id=? AND status!='revoked' AND COALESCE(status_reason,'') NOT LIKE 'revoking:%'",
                      ('revoking:' + reason, key_id))
            row = c.execute(f"SELECT * FROM {self.tp}token_dealer_keys WHERE id=? AND status='blocked' "
                            "AND status_reason LIKE 'revoking:%'", (key_id,)).fetchone()
            return dict(row) if row else None

    def pending_revocations(self):
        with closing(self._conn()) as c:
            return [dict(row) for row in c.execute(
                f"SELECT id, organization_id, activity_id, proxy_token, status_reason "
                f"FROM {self.tp}token_dealer_keys WHERE status='blocked' AND status_reason LIKE 'revoking:%'")]

    def set_key_status(self, key_id, status, reason=None):
        if status not in KEY_STATUSES:
            raise ValueError(status)
        with closing(self._conn()) as c, c:
            c.execute(f"UPDATE {self.tp}token_dealer_keys SET status = ?, status_reason = ?, "
                      f"revoked_at = CASE WHEN ? = 'revoked' THEN ? ELSE revoked_at END WHERE id = ? "
                      "AND status != 'revoked' AND (?='revoked' OR COALESCE(status_reason,'') NOT LIKE 'revoking:%')",
                      (status, reason, status, int(time.time()), key_id, status))

    def record_expiry(self, key_id, expires_at):
        with closing(self._conn()) as c, c:
            c.execute(f"UPDATE {self.tp}token_dealer_keys SET expires_at = ? WHERE id = ?", (expires_at, key_id))

    def pending_deletions(self):
        """Replacements are safe to deliver once the previous key is frozen. Retry cleanup separately."""
        with closing(self._conn()) as c:
            return [dict(row) for row in c.execute(
                f"SELECT k.id, k.organization_id, k.proxy_token FROM {self.tp}token_dealer_keys k "
                f"JOIN {self.tp}token_dealer_sync_state s ON s.object='key:' || k.id "
                f"WHERE k.status='revoked' AND s.desired='deleted' AND s.applied!='deleted'")]

    def key_index(self, tokens=None):
        """proxy_token -> (key_id, activity_id, organization_id) for usage attribution: of every key
        ever issued, or only of the given tokens (the worker passes those of the rows it fetched)."""
        q = f"SELECT id, activity_id, organization_id, proxy_token FROM {self.tp}token_dealer_keys"
        with closing(self._conn()) as c:
            if tokens is None:
                rows = c.execute(q).fetchall()
            else:
                tokens, rows = list(tokens), []
                for i in range(0, len(tokens), 500):
                    chunk = tokens[i:i + 500]
                    rows += c.execute(f"{q} WHERE proxy_token IN ({', '.join('?' for _ in chunk)})", chunk).fetchall()
            return {r['proxy_token']: (r['id'], r['activity_id'], r['organization_id']) for r in rows}

    def organization_ids(self):
        """Organizations with at least one LLM-access activity: the proxies the worker reads usage from."""
        with closing(self._conn()) as c:
            return [r[0] for r in c.execute(
                f"SELECT DISTINCT organization_id FROM {self.tp}token_dealer_activities ORDER BY organization_id")]

    def reconcile_candidates(self):
        """The keys whose proxy state may need a change, with the state last applied, in one query:
        every live key of an active activity (timetables move on their own), and the live keys of
        archived activities that the proxy has not yet been told to close. Archived activities whose
        keys are closed cost nothing per cycle, however many accumulate."""
        q = (f"SELECT k.id, k.status, k.proxy_token, k.expires_at, k.organization_id, k.activity_id, k.lms_user_id, "
             f"CASE WHEN {self._active} THEN 'active' ELSE 'unavailable' END AS activity_status, "
             f"a.override, a.owner_email, a.schedule_json, a.total_tokens, a.slot_tokens, s.applied, "
             f"old.activity_id IS NOT NULL AS has_history, p.desired AS policy_revision, "
             f"a.models_json "
             f"FROM {self.tp}token_dealer_keys k JOIN {self.tp}token_dealer_activities a ON a.id = k.activity_id "
             f"LEFT JOIN (SELECT DISTINCT activity_id, lms_user_id FROM {self.tp}token_dealer_keys WHERE status='revoked') old "
             f"ON old.activity_id=k.activity_id AND old.lms_user_id=k.lms_user_id "
             f"LEFT JOIN {self.tp}token_dealer_sync_state s ON s.object = 'key:' || k.id "
             f"LEFT JOIN {self.tp}token_dealer_sync_state p ON p.object='policy:' || k.id AND p.desired IS NOT p.applied "
             f"WHERE k.status IN ('active', 'blocked') AND COALESCE(k.status_reason,'') NOT LIKE 'revoking:%' "
             f"AND (({self._active}) OR s.applied IS NULL OR s.applied != 'closed') ORDER BY k.id")
        controls, out, zone = {}, [], self._zone()
        with closing(self._conn()) as c:
            for r in c.execute(q):
                aid = r['activity_id']
                if aid not in controls:
                    controls[aid] = _controls(r['schedule_json'], r['models_json'], r['override'], zone)
                out.append({'key': {'id': r['id'], 'status': r['status'], 'proxy_token': r['proxy_token'],
                                     'expires_at': r['expires_at'], 'lms_user_id': r['lms_user_id'], 'has_history': r['has_history']},
                            'activity': {'id': aid, 'organization_id': r['organization_id'], 'status': r['activity_status'],
                                         'override': r['override'], 'owner_email': r['owner_email'], **controls[aid],
                                         'slot_tokens': r['slot_tokens'], 'total_tokens': r['total_tokens']},
                            'policy_revision': r['policy_revision'], 'applied': r['applied']})
        return out

    # ── sync state (what the proxy was last told) ──────────────────────
    def get_sync_state(self, obj):
        with closing(self._conn()) as c:
            r = c.execute(f"SELECT * FROM {self.tp}token_dealer_sync_state WHERE object = ?", (obj,)).fetchone()
            return dict(r) if r else None

    def record_applied(self, obj, state):
        now = int(time.time())
        with closing(self._conn()) as c, c:
            c.execute(f"INSERT INTO {self.tp}token_dealer_sync_state (object, desired, applied, applied_at) VALUES (?, ?, ?, ?) "
                      f"ON CONFLICT(object) DO UPDATE SET desired = excluded.desired, applied = excluded.applied, "
                      f"applied_at = excluded.applied_at, last_error = NULL, last_error_at = NULL", (obj, state, state, now))

    def record_error(self, obj, desired, error):
        now = int(time.time())
        with closing(self._conn()) as c, c:
            c.execute(f"INSERT INTO {self.tp}token_dealer_sync_state (object, desired, last_error, last_error_at) VALUES (?, ?, ?, ?) "
                      f"ON CONFLICT(object) DO UPDATE SET desired = excluded.desired, last_error = excluded.last_error, "
                      f"last_error_at = excluded.last_error_at", (obj, desired, str(error)[:300], now))
