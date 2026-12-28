"""token-dealer control plane (#533): timetables, policy, records, usage ledger, proxy client,
service and worker. No network: the proxy is a fake or an httpx mock transport."""
import json
import sqlite3
from datetime import datetime, timezone

import httpx
from dataclasses import replace

import pytest

from lamb.migrations import MigrationRunner
from lamb.token_dealer import schedule as sched
from lamb.token_dealer.ledger import UsageLedger
from lamb.token_dealer.proxy_client import ProxyClient, ProxyError, ProxyUnavailable
from lamb.token_dealer.service import AllocationError, KeyExists, TokenDealerService, user_ref
from lamb.token_dealer.settings import Settings, SettingsError, limits, from_org_config, pool_sizing_warning
from lamb.token_dealer.store import TokenDealerStore
from lamb.token_dealer.units import tokens_to_units, units_to_tokens
from lamb.token_dealer.worker import Worker, next_boundary

UTC = timezone.utc
WEEKLY = {'timezone': 'Europe/Madrid', 'mode': 'weekly', 'weekly': [{'days': [0], 'start': '15:00', 'end': '17:00'}]}
MONDAY_1600_MADRID = datetime(2026, 10, 12, 14, 0, tzinfo=UTC)   # 16:00 CEST
MONDAY_1700_MADRID = datetime(2026, 10, 12, 15, 0, tzinfo=UTC)
MONDAY_1715_MADRID = datetime(2026, 10, 12, 15, 15, tzinfo=UTC)  # exclusive end with the default margin


# ── units, schedule, settings ──────────────────────────────────────────
def test_units_round_trip():
    assert tokens_to_units(4000) == 0.004 and units_to_tokens(0.004) == 4000 and tokens_to_units(None) is None


def test_weekly_schedule_in_local_time():
    s = sched.validate(WEEKLY)
    assert sched.is_open(s, 'auto', MONDAY_1600_MADRID)
    assert not sched.is_open(s, 'auto', MONDAY_1700_MADRID)          # end is exclusive
    assert not sched.is_open(s, 'auto', datetime(2026, 10, 13, 14, 0, tzinfo=UTC))
    assert sched.is_open(s, 'open', MONDAY_1700_MADRID) and not sched.is_open(s, 'closed', MONDAY_1600_MADRID)
    assert sched.next_change(s, 'auto', MONDAY_1600_MADRID) == MONDAY_1700_MADRID


def test_date_bounds_and_end_of_validity():
    s = sched.validate({'timezone': 'Europe/Madrid', 'mode': 'always', 'from': '2026-10-12', 'until': '2026-10-12'})
    assert sched.is_open(s, 'auto', MONDAY_1600_MADRID)
    assert not sched.is_open(s, 'auto', datetime(2026, 10, 12, 22, 30, tzinfo=UTC))   # 00:30 on the 13th, local
    assert sched.end_of_validity(s) == datetime(2026, 10, 12, 22, 0, tzinfo=UTC)


@pytest.mark.parametrize('bad', [
    {'mode': 'weekly'}, {'mode': 'weekly', 'weekly': [{'days': [0], 'start': '15:05', 'end': '17:00'}]},
    {'mode': 'weekly', 'weekly': [{'days': [7], 'start': '15:00', 'end': '17:00'}]},
    {'mode': 'weekly', 'weekly': [{'days': [0], 'start': '17:00', 'end': '15:00'}]},
    {'timezone': 'Mars/Olympus'}, {'from': '2026-12-01', 'until': '2026-11-01'}, {'mode': 'sometimes'}])
def test_invalid_schedules_are_refused(bad):
    with pytest.raises(sched.ScheduleError):
        sched.validate(bad)


def test_settings_from_org_config_with_env_fallback():
    s = from_org_config({'token_dealer': {'enabled': True, 'policy': 'both', 'models': ['m'],
                                          'teacher_allowance_tokens': 1000, 'teacher_allowances': {'T@x.edu': 5}}},
                        env={'TOKEN_DEALER_PROXY_URL': 'http://proxy:4000/', 'TOKEN_DEALER_PROXY_ADMIN_KEY': 'sk-admin'})
    assert (s.proxy_url, s.public_url, s.proxy_admin_key) == ('http://proxy:4000', 'http://proxy:4000', 'sk-admin')
    assert s.allowance_for('t@x.edu') == 5 and s.allowance_for('other@x.edu') == 1000
    assert 'sk-admin' not in repr(s)
    assert s.default_model == 'm'


def test_student_limits_are_mandatory_even_with_a_shared_ceiling():
    assert limits(0, None, None) == (None, 100000, 5000000)
    assert limits(100, 10, 200) == (100, 10, 200)
    for invalid in [(0, 0, 100), (None, 200, 0), (-1, 200, 100)]:
        with pytest.raises(SettingsError):
            limits(*invalid)


def test_pool_sizing_warning_follows_the_rehearsal_rule():
    assert pool_sizing_warning(13000, 4000, 10)                 # 40,000 of slot caps against a 13,000 pool
    assert pool_sizing_warning(13000, 1000, 10) is None


# ── records ────────────────────────────────────────────────────────────
class Db:
    table_prefix = 'T_'

    def __init__(self, path):
        self.path = path

    def get_connection(self):
        c = sqlite3.connect(self.path)
        c.execute('PRAGMA foreign_keys = ON')
        return c

    def get_organization_by_slug(self, slug):
        return {}  # no system time zone saved: Europe/Madrid


@pytest.fixture
def store(tmp_path):
    db = Db(str(tmp_path / 'lamb.db'))
    with sqlite3.connect(db.path) as c:
        c.execute('CREATE TABLE T_organizations (id INTEGER PRIMARY KEY)')
        c.execute('INSERT INTO T_organizations VALUES (1)')
        MigrationRunner(db)._migration_33(c.cursor())
        MigrationRunner(db)._migration_33(c.cursor())        # idempotent
    return TokenDealerStore(db)


def test_store_round_trips_activities_and_keys(store):
    aid = store.create_activity(resource_link_id='rl-1', organization_id=1, owner_email='t@x.edu', models=['m'],
                                schedule={'mode': 'always'}, slot_tokens=4000, proxy_team_id='team-1')
    a = store.get_activity_by_resource_link('rl-1')
    assert a['id'] == aid and a['models'] == ['m'] and a['schedule'] == {'mode': 'always'} and a['override'] == 'auto'
    kid = store.create_key(aid, 1, 'u1', 'ref', 'sk-abcd', 'hash-1')
    with pytest.raises(sqlite3.IntegrityError):                # one current key per student and activity
        store.create_key(aid, 1, 'u1', 'ref', 'sk-efgh', 'hash-2')
    store.set_key_status(kid, 'revoked', 'rotated')
    kid2 = store.create_key(aid, 1, 'u1', 'ref', 'sk-efgh', 'hash-2')
    assert store.get_current_key(aid, 'u1')['id'] == kid2
    assert store.key_index() == {'hash-1': (kid, aid, 1), 'hash-2': (kid2, aid, 1)}
    store.record_error('key:1', 'closed', 'boom')
    store.record_applied('key:1', 'closed')
    assert store.get_sync_state('key:1')['applied'] == 'closed' and store.get_sync_state('key:1')['last_error'] is None


# ── usage ledger ───────────────────────────────────────────────────────
def log(rid, token, start='2026-10-11T12:41:07.5+00:00', status='success', p=10, c=5):
    return {'request_id': rid, 'api_key': token, 'startTime': start, 'status': status,
            'model_group': 'course-model', 'prompt_tokens': p, 'completion_tokens': c}


def test_ledger_aggregates_per_slot_and_deduplicates(tmp_path):
    # Existing deployments may still contain ten-minute historical buckets.
    ledger = UsageLedger(tmp_path / 'usage.db', slot_seconds=600)
    index = {'h1': (1, 10, 1)}
    rows = [log('a', 'h1'), log('b', 'h1', start='2026-10-11T12:49:59+00:00'), log('c', 'h1', start='2026-10-11T12:50:00+00:00'),
            log('d', 'h1', status='failure', p=0, c=0), log('e', 'not-ours')]
    assert ledger.record(rows, index) == (4, 1)
    assert ledger.record(rows, index) == (0, 5)                 # overlap re-read changes nothing
    assert ledger.totals() == {1: {'requests_ok': 3, 'requests_refused': 1, 'prompt_tokens': 30, 'completion_tokens': 15, 'tokens': 45}}
    assert [s[1:] for s in ledger.slots(10)] == [(2, 1, 30), (1, 0, 15)]
    ledger.set_cursor('p', 100.0)
    ledger.set_cursor('p', 50.0)                                 # never moves back
    assert ledger.cursor('p') == 100.0



def test_ledger_counts_a_request_once_even_twice_in_one_batch(tmp_path):
    ledger = UsageLedger(tmp_path / 'usage.db')
    assert ledger.record([log('f', 'h1'), log('f', 'h1')], {'h1': (1, 10, 1)}) == (1, 1)
    assert ledger.totals()[1]['tokens'] == 15

# ── proxy client ───────────────────────────────────────────────────────
def mock_client(handler):
    return ProxyClient('http://proxy', 'sk-admin', transport=httpx.MockTransport(handler))


def test_client_sends_the_admin_calls_the_proxy_expects():
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, json.loads(req.content) if req.content else dict(req.url.params)))
        assert req.headers['authorization'] == 'Bearer sk-admin'
        if req.url.path == '/key/generate':
            return httpx.Response(200, json={'key': 'sk-student', 'token': 'hash'})
        if req.url.path == '/spend/logs/v2':
            page = int(req.url.params['page'])
            return httpx.Response(200, json={'data': [{'request_id': str(page)}], 'total_pages': 2})
        return httpx.Response(200, json={'team_id': 't1'})

    c = mock_client(handler)
    assert c.generate_key(['m'], 'ref', 't1', 'alias', max_budget=0.007, slot_budget=0.004) == {'key': 'sk-student', 'token': 'hash'}
    c.block_key('hash')
    assert [r['request_id'] for r in c.iter_spend_logs(0, 600)] == ['1', '2']
    body = seen[0][2]
    assert body['budget_limits'] == [{'budget_duration': '10m', 'max_budget': 0.004}] and body['max_budget'] == 0.007
    assert seen[1][1:] == ('/key/block', {'key': 'hash'})
    assert seen[2][2]['start_date'] == '1970-01-01 00:00:00'


def test_client_fails_closed():
    with pytest.raises(ProxyError) as e:
        mock_client(lambda r: httpx.Response(429, text='budget')).block_key('h')
    assert e.value.status == 429

    def down(req):
        raise httpx.ConnectError('refused')
    with pytest.raises(ProxyUnavailable):
        mock_client(down).block_key('h')


# ── service and worker, against a fake proxy ───────────────────────────
class FakeProxy:
    def __init__(self):
        self.calls, self.n, self.logs, self.fail, self.spend_by_key = [], 0, [], set(), {}

    def __getattr__(self, name):
        def call(*a, **kw):
            if name in self.fail:
                raise ProxyUnavailable('down')
            self.calls.append((name, a, kw))
            if name == 'create_team':
                return f"team-{self.names().count('create_team')}"
            if name == 'generate_key':
                self.n += 1
                return {'key': f'sk-secret-{self.n}', 'token': f'hash-{self.n}'}
            if name == 'key_info':
                return {'spend': self.spend_by_key.get(a[0], 0)}
            if name == 'iter_spend_logs':
                return iter(self.logs)
        return call

    def names(self):
        return [c[0] for c in self.calls]


SETTINGS = Settings(enabled=True, proxy_url='http://proxy', proxy_admin_key='k', public_url='https://llm.x/v1',
                    teacher_allowance_tokens=20000, models=['m'])


@pytest.fixture
def svc(store, tmp_path):
    proxy = FakeProxy()
    return TokenDealerService(store, lambda org: SETTINGS, lambda org: proxy, UsageLedger(tmp_path / 'usage.db')), proxy


def test_configure_issue_rotate_revoke(svc):
    service, proxy = svc
    aid, warnings = service.configure_activity(1, 'rl-1', 't@x.edu', ['m'], WEEKLY, slot_tokens=4000, total_tokens=7000)
    assert warnings == [] and proxy.names() == ['create_team']
    issued = service.issue_key(aid, 'u1', now=MONDAY_1600_MADRID)
    assert issued['secret'] == 'sk-secret-1' and issued['endpoint'] == 'https://llm.x/v1'
    gen = proxy.calls[-1]
    assert gen[0] == 'generate_key' and gen[1][1] == user_ref(1, 'u1') and gen[1][5:7] == (0.007, 0.004)
    with pytest.raises(KeyExists):
        service.issue_key(aid, 'u1', now=MONDAY_1600_MADRID)
    service.rotate_key(aid, 'u1')
    assert ('delete_keys', (['hash-1'],), {}) in proxy.calls
    service.revoke_key(service.store.get_current_key(aid, 'u1')['id'])
    assert service.store.get_current_key(aid, 'u1') is None


def test_a_key_issued_while_closed_is_blocked_at_once(svc):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'rl-1', 't@x.edu', ['m'], WEEKLY, slot_tokens=4000)
    service.issue_key(aid, 'u1', now=MONDAY_1715_MADRID)
    assert proxy.names()[-2:] == ['generate_key', 'block_key']


def test_issuance_rolls_back_the_proxy_key_if_recording_fails(svc, monkeypatch):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'rl-1', 't@x.edu', ['m'], WEEKLY, slot_tokens=4000)
    monkeypatch.setattr(service.store, 'create_key', lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError('locked')))
    with pytest.raises(sqlite3.OperationalError):
        service.issue_key(aid, 'u1', now=MONDAY_1600_MADRID)
    assert proxy.names()[-1] == 'delete_keys'


def test_teacher_usage_covers_two_activities_and_a_duplicate_receipt(svc):
    service, proxy = svc
    ids = [service.configure_activity(1, name, 't@x.edu', ['m'], WEEKLY, total_tokens=15000)[0]
           for name in ('rl-1', 'rl-2')]
    for aid in ids:
        service.issue_key(aid, 'u1', now=MONDAY_1600_MADRID)
    first = log('first', 'hash-1', p=10000, c=0)
    service.ledger.record([first, first], service.store.key_index())
    assert service.can_create_activity(1, 't@x.edu')
    service.ledger.record([log('second', 'hash-2', p=10000, c=0)], service.store.key_index())
    assert not service.can_create_activity(1, 'T@x.edu')
    assert service.can_create_activity(1, 'other@x.edu')
    with pytest.raises(AllocationError):
        service.issue_key(ids[0], 'u2', now=MONDAY_1600_MADRID)
    worker = Worker(service.store, service.ledger, service.settings_for, service.client_for)
    assert worker.reconcile(MONDAY_1600_MADRID)['closed'] == 2
    with pytest.raises(SettingsError):
        service.configure_activity(1, 'rl-2', 't@x.edu', ['other'], WEEKLY, slot_tokens=10)


def same_teacher(store, *links):
    """The first two activities were set up by one LMS instructor, the third by another."""
    with store._conn() as c:
        c.execute("CREATE TABLE T_lti_activities(id, resource_link_id, organization_id, activity_type)")
        c.execute("CREATE TABLE T_lms_activities(activity_id, organization_id, owner_id, configured_by)")
        c.execute("CREATE TABLE T_lti_creators(creator_user_id, organization_id, identity_id)")
        for n, link in enumerate(links):
            c.execute("INSERT INTO T_lti_activities VALUES (?,?,1,'llm_access')", (n, link))
            c.execute("INSERT INTO T_lms_activities VALUES (?,1,NULL,?)", (n, 91 if n < 2 else 92))
    store.require_lti = True


@pytest.mark.parametrize("own", ["ana@example.org", "account-7@lamb.invalid"])
def test_one_allowance_when_the_lms_leaves_the_address_out(svc, own):
    """The LMS sent Ana's address in one activity only. Both follow her own allowance."""
    service, _ = svc
    links, addresses = ("rl-one", "rl-two", "rl-other"), ("ana@example.org", "account-7@lamb.invalid", "joan@example.org")
    ids = [service.configure_activity(1, link, owner, ["m"], WEEKLY)[0] for link, owner in zip(links, addresses)]
    for aid in ids:
        service.issue_key(aid, "u1", now=MONDAY_1600_MADRID)
    service.ledger.record([log("first", "hash-1", p=1200, c=0)], service.store.key_index())
    same_teacher(service.store, *links)
    settings = replace(service.settings_for(1), teacher_allowance_tokens=5000, teacher_allowances={own: 1000})
    service.settings_for = lambda org: settings
    stops = [service.teacher_stop(1, owner, MONDAY_1600_MADRID, aid) for owner, aid in zip(addresses, ids)]
    assert stops[0] and stops[0] == stops[1] and not stops[2]
    from lamb.token_dealer.reporting import usage_report
    rows = usage_report(service, service.ledger, 1, settings)["teachers"]
    assert sorted(row["allowance"] for row in rows) == [1000, 5000]


def test_class_balance_follows_the_setup_identity_across_addresses(svc):
    service, _ = svc
    store = service.store
    ids = []
    for link, owner in (("rl-one", "first@example.org"), ("rl-two", "second@example.org"),
                        ("rl-other", "first@example.org")):
        aid, _ = service.configure_activity(1, link, owner, ["m"], WEEKLY)
        service.issue_key(aid, "u1", now=MONDAY_1600_MADRID)
        ids.append(aid)
    service.ledger.record([log("first", "hash-1", p=20000, c=0)], store.key_index())
    same_teacher(store, "rl-one", "rl-two", "rl-other")
    assert service.teacher_stop(1, "second@example.org", MONDAY_1600_MADRID, ids[1])
    assert not service.teacher_stop(1, "first@example.org", MONDAY_1600_MADRID, ids[2])
    # The menu of a new activity counts the same spending, with any address of the same teacher or a new one.
    for address in ("first@example.org", "second@example.org", "account-7@lamb.invalid"):
        assert not service.can_create_activity(1, address, 91), address
        assert service.can_create_activity(1, address, 92), address


def test_worker_reconciles_per_key_and_only_on_change(svc, tmp_path):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'rl-1', 't@x.edu', ['m'], WEEKLY, slot_tokens=4000)
    service.issue_key(aid, 'u1', now=MONDAY_1600_MADRID)
    service.issue_key(aid, 'u2', now=MONDAY_1600_MADRID)
    worker = Worker(service.store, UsageLedger(tmp_path / 'u.db'), lambda o: SETTINGS, lambda o: proxy)
    proxy.calls.clear()
    assert worker.reconcile(MONDAY_1600_MADRID) == {'opened': 0, 'closed': 0, 'errors': 0}
    assert worker.reconcile(MONDAY_1700_MADRID) == {'opened': 0, 'closed': 0, 'errors': 0}
    assert worker.reconcile(MONDAY_1715_MADRID) == {'opened': 0, 'closed': 2, 'errors': 0}
    assert proxy.names() == ['block_key', 'block_key']
    assert worker.reconcile(MONDAY_1715_MADRID) == {'opened': 0, 'closed': 0, 'errors': 0}


def test_teacher_actions_reach_the_proxy_at_once_and_the_worker_retries_failures(svc, tmp_path):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'rl-1', 't@x.edu', ['m'], WEEKLY, slot_tokens=4000)
    k1 = service.issue_key(aid, 'u1', now=MONDAY_1600_MADRID)['key_id']
    service.issue_key(aid, 'u2', now=MONDAY_1600_MADRID)
    proxy.calls.clear()
    assert service.block_student(k1, now=MONDAY_1600_MADRID) == {'opened': 0, 'closed': 1, 'errors': 0}
    assert proxy.names() == ['block_key']
    assert service.set_override(aid, 'closed', now=MONDAY_1600_MADRID) == {'opened': 0, 'closed': 1, 'errors': 0}
    assert service.set_override(aid, 'open', now=MONDAY_1715_MADRID) == {'opened': 1, 'closed': 0, 'errors': 0}
    proxy.fail.add('unblock_key')
    assert service.unblock_student(k1, now=MONDAY_1715_MADRID)['errors'] == 1
    assert service.store.get_key(k1)['status'] == 'active'
    assert service.store.get_sync_state(f'key:{k1}')['last_error']
    proxy.fail.clear()
    worker = Worker(service.store, UsageLedger(tmp_path / 'u.db'), lambda o: SETTINGS, lambda o: proxy)
    assert worker.reconcile(MONDAY_1715_MADRID) == {'opened': 1, 'closed': 0, 'errors': 0}   # retried


def test_archived_activities_cost_nothing_once_their_keys_are_closed(svc, tmp_path):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'rl-1', 't@x.edu', ['m'], WEEKLY, slot_tokens=4000)
    service.issue_key(aid, 'u1', now=MONDAY_1600_MADRID)
    worker = Worker(service.store, UsageLedger(tmp_path / 'u.db'), lambda o: SETTINGS, lambda o: proxy)
    service.store.update_activity(aid, status='archived')
    proxy.calls.clear()
    assert worker.reconcile(MONDAY_1600_MADRID) == {'opened': 0, 'closed': 1, 'errors': 0}
    assert service.store.reconcile_candidates() == []
    assert worker.reconcile(MONDAY_1600_MADRID) == {'opened': 0, 'closed': 0, 'errors': 0}
    assert proxy.names() == ['block_key']


def test_timings_come_from_the_environment_with_production_defaults(monkeypatch):
    from lamb.token_dealer import timing
    for name in ('TOKEN_DEALER_RECONCILE_SECONDS', 'TOKEN_DEALER_INGEST_SECONDS', 'TOKEN_DEALER_INGEST_OVERLAP_SECONDS'):
        monkeypatch.delenv(name, raising=False)
    assert (timing.reconcile_seconds(), timing.ingest_seconds(), timing.ingest_overlap_seconds()) == (30, 60, 600)
    assert timing.usage_delay_seconds() == 90
    monkeypatch.setenv('TOKEN_DEALER_RECONCILE_SECONDS', '10')
    monkeypatch.setenv('TOKEN_DEALER_INGEST_SECONDS', 'soon')
    monkeypatch.setenv('TOKEN_DEALER_INGEST_OVERLAP_SECONDS', '5')
    assert (timing.reconcile_seconds(), timing.ingest_seconds(), timing.ingest_overlap_seconds()) == (10, 60, 60)


def test_worker_ingests_into_the_ledger(svc, tmp_path):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'rl-1', 't@x.edu', ['m'], WEEKLY, slot_tokens=4000)
    service.issue_key(aid, 'u1', now=MONDAY_1600_MADRID)
    worker = Worker(service.store, UsageLedger(tmp_path / 'u.db'), lambda o: SETTINGS, lambda o: proxy)
    proxy.logs = [log('r1', 'hash-1'), log('r2', 'hash-1'), log('r3', 'someone-else')]
    assert worker.ingest(now=MONDAY_1600_MADRID.timestamp()) == {'new': 2, 'skipped': 1, 'errors': 0}
    assert worker.ingest(now=MONDAY_1600_MADRID.timestamp()) == {'new': 0, 'skipped': 3, 'errors': 0}
    assert worker.ledger.totals(activity_id=aid)[1]['tokens'] == 30


def test_ingest_window_reaches_back_by_the_overlap(svc, tmp_path):
    service, proxy = svc
    worker = Worker(service.store, UsageLedger(tmp_path / 'u.db'), lambda o: SETTINGS, lambda o: proxy, overlap=600)
    service.configure_activity(1, 'rl-1', 't@x.edu', ['m'], WEEKLY, slot_tokens=4000)
    worker.ledger.set_cursor('http://proxy', 1000.0)
    worker.ingest(now=2000.0)
    assert [c[1][0] for c in proxy.calls if c[0] == 'iter_spend_logs'] == [400.0]


def test_worker_wakes_on_every_minute_mark():
    assert next_boundary(1791720000.0) == 1791720060 and next_boundary(1791720059.9) == 1791720060


def test_schedule_extends_and_removes_expiry_even_for_blocked_keys(svc):
    service, proxy = svc

    def configure(until):
        return service.configure_activity(1, 'expires', 't@x.edu', ['m'],
            {'mode': 'always', 'until': until, 'timezone': 'Europe/Madrid'}, total_tokens=5000)[0]

    aid = configure('2098-01-03')
    first = service.issue_key(aid, 'u1')['key_id']
    second = service.issue_key(aid, 'u2')['key_id']
    service.block_student(second)
    proxy.calls.clear()
    configure('2098-03-30')
    end = int(sched.end_of_validity(service.store.get_activity(aid)['schedule']).timestamp())
    assert all(service.store.get_key(k)['expires_at'] == end for k in (first, second))
    assert proxy.names() == ['update_team', 'update_key', 'update_key']
    assert all(p['duration'].endswith('s') for name, _, p in proxy.calls if name == 'update_key')
    configure(None)
    assert proxy.calls[-2:] == [('update_key', ('hash-1',), {'duration': '-1'}),
                                ('update_key', ('hash-2',), {'duration': '-1'})]
    assert all(service.store.get_key(k)['expires_at'] is None for k in (first, second))
    assert service.store.get_key(second)['status'] == 'blocked'


def test_open_now_clears_expired_deadline_and_worker_retries_before_unblocking(svc, tmp_path):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'expires', 't@x.edu', ['m'],
                                       {'mode': 'always', 'until': '2020-03-31'}, total_tokens=5000)
    kid = service.issue_key(aid, 'u1')['key_id']
    proxy.fail.add('update_key')
    assert service.set_override(aid, 'open') == {'opened': 0, 'closed': 0, 'errors': 1}
    assert service.store.get_key(kid)['expires_at'] and 'unblock_key' not in proxy.names()
    proxy.fail.clear()
    worker = Worker(service.store, UsageLedger(tmp_path / 'usage.db'), service.settings_for, service.client_for)
    assert worker.reconcile()['opened'] == 1
    assert proxy.calls[-2:] == [('update_key', ('hash-1',), {'duration': '-1'}), ('unblock_key', ('hash-1',), {})]
    assert service.store.get_key(kid)['expires_at'] is None
    other = service.issue_key(aid, 'u2')['key_id']
    assert proxy.calls[-1][1][-1] is None and service.store.get_key(other)['expires_at'] is None
    assert service.set_override(aid, 'auto')['closed'] == 2
    assert proxy.names()[-4:] == ['block_key', 'update_key'] * 2
    assert service.store.get_key(kid)['expires_at']
    proxy.calls.clear()
    worker.reconcile()
    assert not proxy.calls


def test_rotation_does_not_change_commitment_or_forgive_spend(svc):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'lab', 'teacher', ['m'], {}, total_tokens=20000)
    first = service.issue_key(aid, 'u1')['key_id']
    service.block_student(first)
    with pytest.raises(SettingsError, match='blocked'):
        service.rotate_key(aid, 'u1')
    assert proxy.n == 1 and service.store.get_current_key(aid, 'u1')['status'] == 'blocked'
    service.unblock_student(first)
    proxy.spend_by_key['hash-1'] = 0.008
    new = service.rotate_key(aid, 'u1')['key_id']
    assert service.store.get_key(first)['status'] == 'revoked'
    assert service.store.get_key(new)['status'] == 'active'
    assert ('update_key', ('hash-2',), {'max_budget': 0.012}) in proxy.calls
    assert service.can_create_activity(1, 'teacher')
    # A late log changes the available budget once. A duplicate changes nothing.
    ledger = service.ledger
    worker = Worker(service.store, ledger, service.settings_for, service.client_for)
    late = [log('late', 'hash-1', p=8000, c=500)]
    for _ in range(2):
        ledger.record(late, service.store.key_index())
        worker.reconcile()
    assert proxy.calls.count(('update_key', ('hash-2',), {'max_budget': 0.0115})) == 1
    # The next rotation includes usage recorded locally even if the proxy is behind.
    ledger.record([log('recent', 'hash-2', p=400, c=100)], service.store.key_index())
    service.rotate_key(aid, 'u1')
    assert ('update_key', ('hash-3',), {'max_budget': 0.011}) in proxy.calls
    service.configure_activity(1, 'lab', 'teacher', ['m'], {}, total_tokens=16000)
    assert ('update_key', ('hash-3',), {'models': ['m'], 'max_budget': 0.007, 'budget_limits': [{'budget_duration': '10m', 'max_budget': 0.1}]}) in proxy.calls
    proxy.spend_by_key['hash-3'] = 0.007
    with pytest.raises(AllocationError, match='used the total'):
        service.rotate_key(aid, 'u1')
    assert service.store.get_current_key(aid, 'u1')['proxy_token'] == 'hash-3'
    other, _ = service.configure_activity(1, 'other', 'teacher', ['m'], {}, total_tokens=4000)
    service.issue_key(other, 'u1')
    assert proxy.calls[-1][1][5] == 0.004


@pytest.mark.parametrize('fault', ['generate_key', 'key_info', 'block_key', 'update_key', 'store', 'inactive'])
def test_failed_replacement_preserves_current_key(svc, fault, monkeypatch):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'lab', 'teacher', ['m'], {}, total_tokens=5000)
    first = service.issue_key(aid, 'u1')['key_id']
    proxy.spend_by_key['hash-1'] = 0.002
    proxy.calls.clear()
    if fault == 'store':
        def fail(*args, **kwargs):
            raise sqlite3.OperationalError('unavailable')
        monkeypatch.setattr(service.store, 'create_key', fail)
    elif fault == 'inactive':
        service.store.update_activity(aid, status='archived')
    else:
        proxy.fail.add(fault)
    with pytest.raises((ProxyError, sqlite3.OperationalError, SettingsError)):
        service.rotate_key(aid, 'u1')
    assert service.store.get_current_key(aid, 'u1')['id'] == first
    assert ('delete_keys', (['hash-1'],), {}) not in proxy.calls
    if fault in ('inactive', 'generate_key'):
        assert not proxy.calls
    else:
        assert ('delete_keys', (['hash-2'],), {}) in proxy.calls
        if fault != 'block_key':
            assert proxy.calls[-1] == ('unblock_key', ('hash-1',), {})


def test_failure_cleaning_up_a_frozen_key_is_retried(svc):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'lab', 'teacher', ['m'], {}, total_tokens=5000)
    service.issue_key(aid, 'u1')
    proxy.fail.add('delete_keys')
    assert service.rotate_key(aid, 'u1')['secret'] == 'sk-secret-2'
    assert ('block_key', ('hash-1',), {}) in proxy.calls
    assert [k['proxy_token'] for k in service.store.pending_deletions()] == ['hash-1']
    proxy.fail.clear()
    Worker(service.store, service.ledger, service.settings_for, service.client_for).reconcile()
    assert service.store.pending_deletions() == []
    assert ('delete_keys', (['hash-1'],), {}) in proxy.calls


def test_teacher_block_during_replacement_wins(svc, monkeypatch):
    from lamb.token_dealer.store import KeyChanged
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'lab', 'teacher', ['m'], {}, total_tokens=5000)
    first = service.issue_key(aid, 'u1')['key_id']
    save = service.store.create_key

    def block_then_save(*args, **kwargs):
        service.block_student(first)
        return save(*args, **kwargs)

    monkeypatch.setattr(service.store, 'create_key', block_then_save)
    with pytest.raises(KeyChanged):
        service.rotate_key(aid, 'u1')
    assert 'unblock_key' not in proxy.names()
    assert service.store.get_current_key(aid, 'u1')['status'] == 'blocked'
    assert ('delete_keys', (['hash-2'],), {}) in proxy.calls


def test_late_charge_exhausts_replacement_until_limit_is_raised(svc):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'lab', 'teacher', ['m'], {}, total_tokens=5000)
    service.issue_key(aid, 'u1')
    second = service.rotate_key(aid, 'u1')['key_id']
    service.ledger.record([log('last', 'hash-1', p=4900, c=100)], service.store.key_index())
    worker = Worker(service.store, service.ledger, service.settings_for, service.client_for)
    assert worker.reconcile()['closed'] == 1
    assert service.set_override(aid, 'open')['opened'] == 0
    assert service.store.get_key(second)['status'] == 'active'
    service.configure_activity(1, 'lab', 'teacher', ['m'], {}, total_tokens=6000)
    assert proxy.calls[-2][2]['max_budget'] == 0.001
    assert proxy.calls[-1] == ('unblock_key', ('hash-2',), {})


@pytest.mark.parametrize('bad', [None, -1, 'invalid'])
def test_unavailable_spend_keeps_original_key(svc, bad):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'lab', 'teacher', ['m'], {}, total_tokens=5000)
    first = service.issue_key(aid, 'u1')['key_id']
    proxy.spend_by_key['hash-1'] = bad
    with pytest.raises(ProxyError):
        service.rotate_key(aid, 'u1')
    assert service.store.get_current_key(aid, 'u1')['id'] == first
    assert proxy.calls[-1] == ('unblock_key', ('hash-1',), {})
