"""The token-dealer worker: its own process, never part of the web server.

    python -m lamb.token_dealer.worker            # loops until stopped
    python -m lamb.token_dealer.worker --once     # one reconcile and one ingestion, then exit

Two jobs on one lock (only one worker runs per deployment); intervals in timing.py, from the environment:
  reconcile, every 30 s and right after each minute mark: make the proxy's block state of every
    live key match LAMB's view (timetable, instructor override, key status). Teachers' actions are
    applied at once by the service; this is the timetable driver and the safety net. Per key, not
    per team: a key block takes effect at once on every proxy instance that shares Redis; a team
    block waits out a 60 s auth cache.
  ingest, every 60 s: pull the proxy's spend logs from an overlapping window (600 s by default) and
    add them to the usage ledger, deduplicated on request id. Spend logs reach the proxy's database
    in batches, 10 to 30 s after the request, stamped with the request's start time.
It can run on another machine than LAMB's web server as long as it reaches LAMB's database and
the proxy; the ledger file is its own.
"""
import argparse
import fcntl
import logging
import os
import signal
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import cache

from . import timing
from .heartbeat import Heartbeat
from .interval import prior_in_slot
from .service import teacher_stop, teacher_usage
from .store import KeyChanged
from .service import desired_state, discard_retired, finish_revocation, prior_spend, reconcile_key

log = logging.getLogger('lamb.token_dealer.worker')
BOUNDARY = 60          # timetables change only on minute marks: reconcile right after each one
AHEAD = 60             # seconds past now in the query window (proxy clock skew)


@contextmanager
def _attempt(job, out):
    """Retry the failing unit on the next tick. Never log gateway bodies or settings."""
    try:
        yield
    except Exception as error:
        # Interrupts and process termination still propagate.
        out['errors'] += 1
        log.warning('%s failed (%s). Retrying on the next cycle.', job, type(error).__name__)


def _rows(read, out):
    with _attempt('Read timetable queue', out):
        return read()
    return ()


class Worker:
    def __init__(self, store, ledger, settings_for, client_for, overlap=None):
        self.store, self.ledger, self.settings_for, self.client_for = store, ledger, settings_for, client_for
        self.overlap = timing.ingest_overlap_seconds() if overlap is None else overlap

    def desired(self, activity, key, now):
        return desired_state(activity, key, now)

    def reconcile(self, now=None):
        """Returns {'opened': n, 'closed': n, 'errors': n}. One query reads only the keys that can need a
        change (store.reconcile_candidates); the proxy is called only for those whose state differs."""
        now = now or datetime.now(timezone.utc)
        out = {'opened': 0, 'closed': 0, 'errors': 0}
        client_for = cache(self.client_for)
        for key in _rows(self.store.pending_revocations, out):
            with _attempt('Revoke key', out):
                if not finish_revocation(self.store, self.ledger, client_for, key):
                    out['errors'] += 1
        for retired in _rows(self.store.pending_deletions, out):
            with _attempt('Retire key', out):
                if not discard_retired(self.store, client_for, retired):
                    out['errors'] += 1

        # A late spend log can reduce what is left on a replacement key.
        @cache
        def prior(activity_id):
            return prior_spend(self.store, self.ledger, activity_id)

        @cache
        def slot_spend(activity_id):
            activity = self.store.get_activity(activity_id)
            if not activity.get('slot_minutes'):
                activity['slot_minutes'] = self.settings_for(activity['organization_id']).slot_minutes
            return activity['slot_minutes'], prior_in_slot(self.store, self.ledger, activity, now)

        settings_for = cache(self.settings_for)

        @cache
        def balances(org):
            return teacher_usage(self.store, self.ledger, org, settings_for(org), now)

        @cache
        def available(org):
            allowed = set(settings_for(org).models)
            if self.store.require_lti:
                # A failed catalogue read is not proof of withdrawal.
                with _attempt('Read gateway models', out):
                    return allowed.intersection(client_for(org).list_models())
            return allowed

        @cache
        def controls(aid, org, owner, models):
            settings = settings_for(org)
            stop = teacher_stop(settings, owner, balances(org), aid)
            if not settings.enabled:
                return stop
            valid = available(org)
            if any(m not in valid for m in models):
                fallback = settings.default_model
                if fallback not in valid:
                    return 'The organization default model is unavailable.'
                updated = list(dict.fromkeys(m if m in valid else fallback for m in models))
                a = self.store.get_activity(aid)
                if a['models'] != list(models):
                    return 'The model selection changed.'
                client_for(org).update_team(a['proxy_team_id'], models=updated)
                try:
                    self.store.update_activity(aid, models=updated, expected_models=a['models'], sync_key_policy=True)
                except KeyChanged:
                    # The instructor's newer choice wins at the gateway too.
                    client_for(org).update_team(a['proxy_team_id'], models=self.store.get_activity(aid)['models'])
                    raise
                log.warning('Activity %s switched to the organization default model.', aid)
                # Re-read pending policies for this batch, including previously idle keys.
                pending[aid] = self.store.pending_policies(aid)
            return stop

        pending = {}
        for c in _rows(self.store.reconcile_candidates, out):
            with _attempt('Apply timetable', out):
                k, a = c['key'], c['activity']
                if a.get('invalid_controls'):
                    out['errors'] += 1
                    log.warning('Unreadable timetable or policy for activity %s. Keeping access closed.', a['id'])
                if a['status'] == 'active' and not a.get('invalid_controls'):
                    a['usage_stop'] = 'Allowance or models unavailable.'
                    with _attempt('Apply organization controls', out):
                        a['usage_stop'] = controls(a['id'], a['organization_id'], a['owner_email'], tuple(a['models']))
                    if a['id'] in pending and k['id'] in pending[a['id']]:
                        c['policy_revision'] = True
                used = slot_used = None
                if k['has_history'] and a['status'] == 'active':
                    if a['total_tokens']:
                        used = prior(a['id']).get(k['lms_user_id'])
                    if a['slot_tokens']:
                        a['slot_minutes'], carried = slot_spend(a['id'])
                        slot_used = carried.get(k['lms_user_id'])
                reconcile_key(self.store, client_for, a, k, c['applied'], now, out, used, slot_used,
                              c.get('policy_revision'))
        return out

    def _record_batch(self, batch, organizations, out):
        # A proxy can serve several schools. Only keys belonging to a school
        # on this proxy can receive usage from its spend logs.
        index = self.store.key_index({row['api_key'] for row in batch if row.get('api_key')})
        matching = {token: hit for token, hit in index.items() if hit[2] in organizations}
        try:
            new, skipped = self.ledger.record(batch, matching)
        except (ValueError, KeyError, TypeError, OverflowError):
            if len(batch) == 1:
                out['errors'] += 1
                return
            # One malformed row should not hold up the whole class. A failed
            # batch rolls back, so split only the exceptional batch and retry.
            middle = len(batch) // 2
            self._record_batch(batch[:middle], organizations, out)
            self._record_batch(batch[middle:], organizations, out)
        else:
            out['new'] += new
            out['skipped'] += skipped

    def ingest(self, now=None):
        """Read a bounded batch at a time and advance each completed scan, even if quiet."""
        now = time.time() if now is None else now
        out = {'new': 0, 'skipped': 0, 'errors': 0}
        sources = {}
        for org in self.store.organization_ids():
            with _attempt('Read gateway settings', out):
                source = self.settings_for(org).proxy_url
                if source:
                    sources.setdefault(source, []).append(org)

        for source, organizations in sources.items():
            with _attempt('Scan gateway usage', out):
                previous_errors = out['errors']
                last = self.ledger.cursor(source)
                if last is None:
                    # Pin the start before reading. An interrupted first read
                    # might resume more than an hour later.
                    last = now - 3600
                    self.ledger.set_cursor(source, last)
                start = last - self.overlap
                client = self.client_for(organizations[0])
                batch = []
                for row in client.iter_spend_logs(start, now + AHEAD):
                    if not isinstance(row, dict) or (row.get('api_key') is not None
                                                     and not isinstance(row['api_key'], str)):
                        out['errors'] += 1
                        continue
                    batch.append(row)
                    if len(batch) == 500:
                        self._record_batch(batch, organizations, out)
                        batch = []
                if batch:
                    self._record_batch(batch, organizations, out)
                if out['errors'] != previous_errors:
                    log.warning('Invalid gateway usage entries. Retaining the previous scan position.')
                    continue
                # Move even a quiet source forward to avoid replay after receipt expiry.
                self.ledger.set_cursor(source, now)
        return out


def next_boundary(t, step=BOUNDARY):
    """The first minute mark after t: a reconcile there makes timetable changes take effect at once
    instead of up to one cycle late (swarm run, 2026-10-11: openings were up to 9.9 s late)."""
    return (int(t) // step + 1) * step


def _production():
    """Wire the worker to LAMB's database, organization settings and proxies."""
    from . import wiring
    path = wiring.ledger_path()
    return Worker(wiring.store(), wiring.ledger(), wiring.settings_for, wiring.client_for), path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--once', action='store_true')
    ap.add_argument('--reconcile-every', type=float, default=timing.reconcile_seconds(),
                    help='seconds between reconciles (TOKEN_DEALER_RECONCILE_SECONDS, default 30)')
    ap.add_argument('--ingest-every', type=float, default=timing.ingest_seconds(),
                    help='seconds between usage ingestions (TOKEN_DEALER_INGEST_SECONDS, default 60)')
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    worker, ledger_path = _production()
    log.info('reconcile every %ss and after each minute mark; ingest every %ss, re-reading %ss',
             args.reconcile_every, args.ingest_every, worker.overlap)
    with open(ledger_path + '.lock', 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.error('another token-dealer worker holds %s.lock; exiting', ledger_path)
            return 1
        return run(worker, args)


def run(worker, args):
    stop = []
    pulse = Heartbeat(None if args.once else os.getenv('TOKEN_DEALER_HEALTH_FILE'),
                      args.reconcile_every, args.ingest_every)
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    next_r = next_i = next_p = 0.0
    next_b = next_boundary(time.time())
    while not stop:
        t = time.time()
        if t >= next_b + 0.2:
            next_r = t
            next_b = next_boundary(t)
        if t >= next_i:
            i = dict(new=0, skipped=0, errors=0)
            with _attempt('Read usage', i):
                i.update(worker.ingest())
            next_i = t + args.ingest_every
            if i['new']:
                next_r = t
            if t >= next_p and not i['errors']:
                # Keep receipts during an interrupted scan or proxy outage.
                with _attempt('Prune receipts', i):
                    worker.ledger.prune_seen(max(86400, worker.overlap + AHEAD + 2))
                    next_p = t + 3600
            if i['new'] or i['errors']:
                log.info('ingest %s', i)
            pulse.completed('ingest', i['errors'])
        if t >= next_r:
            r = dict(opened=0, closed=0, errors=0)
            with _attempt('Reconcile timetables', r):
                r.update(worker.reconcile())
            pulse.completed('reconcile', r['errors'])
            if r['opened'] or r['closed'] or r['errors']:
                log.info('reconcile %s', r)
            next_r = t + args.reconcile_every
        if args.once:
            return int(bool(r['errors'] or i['errors']))
        time.sleep(0.2)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
