"""Usage ledger: what the proxy served or logged as failed, aggregated per key, slot and model.

Kept in its own SQLite file, not LAMB's database: at classroom scale the proxy logs hundreds of
requests a second, and LAMB's database must not compete for its write lock. LAMB's screens need
totals, so the ledger keeps totals plus the request ids of the last day for deduplication.
"""
import hashlib
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_slot (
  key_id INTEGER NOT NULL, activity_id INTEGER NOT NULL, organization_id INTEGER NOT NULL,
  slot_start INTEGER NOT NULL, model TEXT NOT NULL,
  requests_ok INTEGER NOT NULL DEFAULT 0, requests_refused INTEGER NOT NULL DEFAULT 0,
  prompt_tokens INTEGER NOT NULL DEFAULT 0, completion_tokens INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (key_id, slot_start, model));
CREATE INDEX IF NOT EXISTS idx_usage_slot_activity ON usage_slot (activity_id, slot_start);
CREATE INDEX IF NOT EXISTS idx_usage_slot_org ON usage_slot (organization_id,activity_id,key_id,model);
CREATE TABLE IF NOT EXISTS seen_request (request_id TEXT PRIMARY KEY, seen_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS key_last_use (
  key_id INTEGER PRIMARY KEY, activity_id INTEGER NOT NULL, organization_id INTEGER NOT NULL,
  last_used_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS final_spend (
  key_id INTEGER PRIMARY KEY, activity_id INTEGER NOT NULL, tokens INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS final_spend_activity ON final_spend(activity_id);
CREATE TABLE IF NOT EXISTS ingest_cursor (source TEXT PRIMARY KEY, last_start REAL NOT NULL, updated_at INTEGER NOT NULL);
"""


def _epoch(ts):
    if type(ts) in (int, float):
        return float(ts)
    value = datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()


def _count(value):
    if value is None:
        return 0
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError('Invalid token count')
    return value


class UsageLedger:
    def __init__(self, path, slot_seconds=60):
        self.path, self.slot = str(path), slot_seconds
        with closing(self._conn()) as c, c:
            c.executescript(SCHEMA)

    def _conn(self):
        c = sqlite3.connect(self.path, timeout=10.0)
        c.execute('PRAGMA journal_mode=WAL')
        c.row_factory = sqlite3.Row
        return c

    def freeze_spend(self, key_id, activity_id, tokens):
        """Keep the proxy reading taken before retiring a key. Logs can arrive later."""
        with closing(self._conn()) as c, c:
            c.execute('INSERT INTO final_spend (key_id, activity_id, tokens) VALUES (?, ?, ?) '
                      'ON CONFLICT(key_id) DO UPDATE SET tokens = MAX(tokens, excluded.tokens)',
                      (key_id, activity_id, tokens))

    def billed(self, activity_id, totals=None):
        """Use the higher of the proxy snapshot and the actual usage, never add them."""
        if totals is None:
            totals = self.totals(activity_id=activity_id)
        tokens = {kid: row['tokens'] for kid, row in totals.items()}
        with closing(self._conn()) as c:
            for kid, amount in c.execute('SELECT key_id, tokens FROM final_spend WHERE activity_id=?', (activity_id,)):
                tokens[kid] = max(tokens.get(kid, 0), amount)
        return tokens

    def record(self, rows, key_index):
        """Add one batch. Only a row attributed to a LAMB key consumes its request id."""
        now = int(time.time())
        pending, ids = [], set()
        skipped = 0
        for row in rows:
            rid = row.get('request_id')
            hit = key_index.get(row.get('api_key'))
            if not hit:
                skipped += 1
                continue
            if not isinstance(rid, str) or not rid:
                raise ValueError('Missing usage request id')
            # Two independent proxies can return the same upstream request id.
            # The local key id is stable across re-reads, including after retirement.
            receipt = 'v2:' + hashlib.sha256(f'{hit[0]}:{rid}'.encode()).hexdigest()
            pending.append((row, hit, rid, receipt))
            ids.update((rid, receipt))
        if not pending:
            return 0, skipped

        ids = list(ids)
        new = 0
        with closing(self._conn()) as c, c:
            # Honor legacy, unscoped ids already ingested before the upgrade.
            seen = set()
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                seen.update(r[0] for r in c.execute(
                    f"SELECT request_id FROM seen_request WHERE request_id IN ({', '.join('?' for _ in chunk)})", chunk))
            for row, hit, rid, receipt in pending:
                if rid in seen or receipt in seen:
                    skipped += 1
                    continue
                if not c.execute('INSERT OR IGNORE INTO seen_request VALUES (?, ?)', (receipt, now)).rowcount:
                    skipped += 1
                    continue
                seen.add(receipt)
                key_id, activity_id, org_id = hit
                ok = row.get('status', 'success') == 'success'
                timestamp = _epoch(row['startTime'])
                slot = int(timestamp // self.slot * self.slot)
                prompt = _count(row.get('prompt_tokens')) if ok else 0
                completion = _count(row.get('completion_tokens')) if ok else 0
                model = row.get('model_group') or row.get('model') or ''
                if not isinstance(model, str):
                    raise ValueError('Invalid usage model')
                c.execute(
                    'INSERT INTO usage_slot VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(key_id, slot_start, model) DO UPDATE SET '
                    'requests_ok = requests_ok + excluded.requests_ok, requests_refused = requests_refused + excluded.requests_refused, '
                    'prompt_tokens = prompt_tokens + excluded.prompt_tokens, completion_tokens = completion_tokens + excluded.completion_tokens',
                    (key_id, activity_id, org_id, slot, model, int(ok), int(not ok), prompt, completion))
                if ok:
                    c.execute(
                        'INSERT INTO key_last_use VALUES (?, ?, ?, ?) ON CONFLICT(key_id) DO UPDATE SET '
                        'last_used_at=MAX(last_used_at,excluded.last_used_at) '
                        'WHERE activity_id=excluded.activity_id AND organization_id=excluded.organization_id',
                        (key_id, activity_id, org_id, int(timestamp)))
                new += 1
        return new, skipped

    def cursor(self, source):
        with closing(self._conn()) as c:
            r = c.execute('SELECT last_start FROM ingest_cursor WHERE source = ?', (source,)).fetchone()
            return r['last_start'] if r else None

    def set_cursor(self, source, last_start):
        with closing(self._conn()) as c, c:
            c.execute('INSERT INTO ingest_cursor VALUES (?, ?, ?) ON CONFLICT(source) DO UPDATE SET '
                      'last_start = MAX(last_start, excluded.last_start), updated_at = excluded.updated_at',
                      (source, last_start, int(time.time())))

    def prune_seen(self, older_than_seconds=86400):
        with closing(self._conn()) as c, c:
            return c.execute('DELETE FROM seen_request WHERE seen_at < ?', (int(time.time()) - older_than_seconds,)).rowcount

    def totals(self, key_ids=None, activity_id=None, since=None, before=None):
        """Per-key totals: {key_id: {requests_ok, requests_refused, prompt_tokens, completion_tokens, tokens}}."""
        q, args = ('SELECT key_id, SUM(requests_ok) ok, SUM(requests_refused) refused, SUM(prompt_tokens) p, '
                   'SUM(completion_tokens) cpl FROM usage_slot WHERE 1=1'), []
        if activity_id is not None:
            q += ' AND activity_id = ?'
            args.append(activity_id)
        if before is not None:
            q += ' AND slot_start < ?'
            args.append(int(before))
        if key_ids is not None:
            q += f" AND key_id IN ({', '.join('?' for _ in key_ids)})"
            args += list(key_ids)
        if since is not None:
            q += ' AND slot_start >= ?'
            args.append(int(since))
        with closing(self._conn()) as c:
            return {r['key_id']: {'requests_ok': r['ok'], 'requests_refused': r['refused'], 'prompt_tokens': r['p'],
                                  'completion_tokens': r['cpl'], 'tokens': r['p'] + r['cpl']}
                    for r in c.execute(q + ' GROUP BY key_id', args)}

    def teacher_totals(self, org, accounts, start, end):
        """One snapshot per organization. Replace provisional usage as late requests arrive."""
        if not accounts:
            return {}
        with closing(self._conn()) as c, c:
            c.execute("BEGIN")
            spend = {(aid, kid): (total, recent) for aid, kid, total, recent in c.execute(
                "SELECT activity_id,key_id,SUM(prompt_tokens+completion_tokens),"
                "SUM(CASE WHEN slot_start>=? AND slot_start<? THEN prompt_tokens+completion_tokens ELSE 0 END) "
                "FROM usage_slot WHERE organization_id=? GROUP BY activity_id,key_id", (start, end, org))}
            result = {}
            for ref, (owner, retired) in accounts.items():
                total, recent = spend.get(ref, (0, 0))
                if retired:
                    row = c.execute("SELECT tokens FROM final_spend WHERE activity_id=? AND key_id=?", ref).fetchone()
                    pending = max(0, row[0] - total) if row else 0
                    total += pending
                    if start <= retired < end:
                        recent += pending
                counts = result.setdefault(owner, [0, 0])
                counts[0] += total
                counts[1] += recent
            return result

    def organization_usage(self, organization_id, keys):
        """Totals per key and alias, plus spend known only from retiring a key.

        Read both tables in one snapshot so a late log replaces a provisional
        balance even if ingestion runs during a report. Match both local ids.
        """
        by_activity, logged, pending = {}, {}, {}
        with closing(self._conn()) as c, c:
            c.execute('BEGIN')
            for aid, kid, alias, ok, failed, inp, out in c.execute(
                    "SELECT activity_id,key_id,model,SUM(requests_ok),SUM(requests_refused),"
                    "SUM(prompt_tokens),SUM(completion_tokens) FROM usage_slot "
                    "WHERE organization_id=? GROUP BY activity_id,key_id,model", (organization_id,)):
                if kid not in keys.get(aid, {}):
                    continue
                by_activity.setdefault(aid, []).append((alias, ok, failed, inp, out))
                logged[kid] = logged.get(kid, 0) + inp + out
            ids = [kid for group in keys.values() for kid in group]
            for i in range(0, len(ids), 500):
                batch = ids[i:i+500]
                for aid, kid, tokens in c.execute(
                        "SELECT activity_id,key_id,tokens FROM final_spend "
                        f"WHERE key_id IN ({','.join('?' for _ in batch)})", batch):
                    if kid in keys.get(aid, {}):
                        pending[aid] = pending.get(aid, 0) + max(0, tokens - logged.get(kid, 0))
        return by_activity, pending

    def last_use(self, organization_id, activity_id, *, key_id=None):
        """Latest successful request, with an explicit bucket label for old aggregate-only records."""
        args = [organization_id, activity_id]
        scope = 'u.organization_id=? AND u.activity_id=? AND u.requests_ok>0'
        if key_id is not None:
            scope += ' AND u.key_id=?'
            args.append(key_id)
        query = ('SELECT u.key_id, MAX(u.slot_start), k.last_used_at FROM usage_slot u '
                 'LEFT JOIN key_last_use k ON k.key_id=u.key_id AND k.activity_id=u.activity_id '
                 f'AND k.organization_id=u.organization_id WHERE {scope}'
                 ' GROUP BY u.key_id,k.last_used_at')
        with closing(self._conn()) as c:
            return {kid: (exact, False) if exact is not None and exact >= start else (start, True)
                    for kid, start, exact in c.execute(query, args)}

    def days(self, organization_id, activity_id, *, limit=None):
        """UTC days with activity. No student, key or request identifiers."""
        sql = ("SELECT date(slot_start,'unixepoch') AS day,SUM(requests_ok) AS ok,"
               "SUM(requests_refused) AS failed,SUM(prompt_tokens) AS input,"
               "SUM(completion_tokens) AS output FROM usage_slot "
               "WHERE organization_id=? AND activity_id=? GROUP BY day ORDER BY day DESC LIMIT ?")
        with closing(self._conn()) as c:
            return [dict(row) for row in c.execute(
                sql, (organization_id, activity_id, -1 if limit is None else limit))]

    def slots(self, activity_id, since=None):
        """Per-slot totals for one activity: [(slot_start, requests_ok, requests_refused, tokens)]."""
        q, args = ('SELECT slot_start, SUM(requests_ok), SUM(requests_refused), SUM(prompt_tokens + completion_tokens) '
                   'FROM usage_slot WHERE activity_id = ?'), [activity_id]
        if since is not None:
            q += ' AND slot_start >= ?'
            args.append(int(since))
        with closing(self._conn()) as c:
            return [tuple(r) for r in c.execute(q + ' GROUP BY slot_start ORDER BY slot_start', args)]
