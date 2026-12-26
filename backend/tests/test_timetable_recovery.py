"""An unavailable class or usage ledger must not suspend other timetables."""
from contextlib import closing
import json
import re
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lamb.token_dealer import heartbeat, worker
from lamb.token_dealer.proxy_client import ProxyUnavailable
from tests.test_token_dealer import WEEKLY, store, svc  # noqa: F401
from tests.test_token_dealer_ingest import request, rig  # noqa: F401
from tests.test_token_dealer_lti import configure, env  # noqa: F401
from tests.test_token_dealer_reconcile import after, classroom, during


def another_class(service, org=1, now=during):
    if org != 1:
        with closing(service.store._conn()) as conn, conn:
            conn.execute("INSERT INTO T_organizations VALUES (?)", (org,))
    # classroom() clears the trace. The fake gateway counts team creations to name its teams.
    service.client_for(1).calls.append(('create_team', (), {}))
    aid, _ = service.configure_activity(org, 'class-2', 'teacher', ['m'], WEEKLY, slot_tokens=4000)
    return service.issue_key(aid, 'student-2', now=now)['key_id']


@pytest.mark.parametrize('bad', ['{', '[]', 'null', '{"timezone":"bad/private"}',
                                 '{"mode":"weekly","weekly":[42]}'])
def test_bad_timetable_closes_that_class_and_others_still_follow_the_clock(svc, bad, caplog):
    service, proxy, task, aid, kid = classroom(svc, now=during)
    other = another_class(service, org=2)
    with closing(task.store._conn()) as conn, conn:
        original = conn.execute('SELECT schedule_json FROM T_token_dealer_activities WHERE id=?', (aid,)).fetchone()[0]
        conn.execute('UPDATE T_token_dealer_activities SET schedule_json=? WHERE id=?', (bad, aid))
    proxy.calls.clear()
    assert task.reconcile(after) == dict(closed=2, opened=0, errors=1)
    assert proxy.names() == ['block_key', 'block_key']
    for key in (kid, other):
        assert task.store.get_sync_state(f'key:{key}')['applied'] == 'closed'
    # No continuous gateway writes for a class waiting on a correction.
    proxy.calls.clear()
    assert task.reconcile(during) == dict(closed=0, opened=1, errors=1)
    assert proxy.names() == ['unblock_key']
    assert task.store.get_sync_state(f'key:{kid}')['applied'] == 'closed'
    assert 'bad/private' not in caplog.text
    with closing(task.store._conn()) as conn, conn:
        conn.execute('UPDATE T_token_dealer_activities SET schedule_json=? WHERE id=?', (original, aid))
    assert task.reconcile(during) == dict(closed=0, opened=1, errors=0)
    assert task.store.get_sync_state(f'key:{kid}')['applied'] == 'open'


def test_unreadable_pending_models_keep_the_policy_pending(svc):
    service, proxy, task, aid, kid = classroom(svc)
    other = another_class(service, now=after)
    task.store.start_transition(f'policy:{kid}', 'revision')
    with closing(task.store._conn()) as conn, conn:
        conn.execute("UPDATE T_token_dealer_activities SET models_json='{' WHERE id=?", (aid,))
    assert task.reconcile(during) == dict(closed=0, opened=1, errors=1)
    assert task.store.get_sync_state(f'key:{kid}')['applied'] == 'closed'
    assert task.store.get_sync_state(f'key:{other}')['applied'] == 'open'
    assert task.store.get_sync_state(f'policy:{kid}')['applied'] is None
    with closing(task.store._conn()) as conn, conn:
        conn.execute("UPDATE T_token_dealer_activities SET models_json=? WHERE id=?", (json.dumps(['m']), aid))
    assert task.reconcile(during) == dict(closed=0, opened=1, errors=0)
    assert task.store.get_sync_state(f'policy:{kid}')['applied'] == 'revision'


def test_temporary_gateway_configuration_error_waits_for_next_round(svc, monkeypatch, caplog):
    service, proxy, task, _, kid = classroom(svc, now=during)
    other = another_class(service, org=2)
    original = task.client_for

    def lookup(org):
        if org == 1:
            raise ValueError('private request details')
        return original(org)

    monkeypatch.setattr(task, 'client_for', lookup)
    assert task.reconcile(after) == dict(opened=0, closed=1, errors=1)
    assert task.store.get_sync_state(f'key:{other}')['applied'] == 'closed'
    assert 'private request' not in caplog.text
    monkeypatch.setattr(task, 'client_for', original)
    assert task.reconcile(after) == dict(opened=0, closed=1, errors=0)
    assert task.store.get_sync_state(f'key:{kid}')['applied'] == 'closed'


@pytest.mark.parametrize('phase', ['pending_revocations', 'pending_deletions'])
def test_retirement_queue_fault_does_not_skip_the_next_class(svc, monkeypatch, phase):
    _, _, task, _, kid = classroom(svc, now=during)
    monkeypatch.setattr(task.store, phase, Mock(side_effect=sqlite3.OperationalError('busy')))
    assert task.reconcile(after) == dict(opened=0, closed=1, errors=1)
    assert task.store.get_sync_state(f'key:{kid}')['applied'] == 'closed'


@pytest.mark.parametrize('stage', ['settings', 'cursor', 'save', 'batch'])
def test_usage_read_fault_isolated_to_one_gateway_and_previous_position_kept(rig, monkeypatch, stage, caplog):
    task = rig.worker
    task.ingest(9900)
    rig.a.rows = [request('a')]
    rig.b.rows = [request('b', 'two')]
    owner, method = {'settings': (task, 'settings_for'), 'cursor': (rig.ledger, 'cursor'),
                     'save': (rig.ledger, 'set_cursor'), 'batch': (task.store, 'key_index')}[stage]
    original = getattr(owner, method)

    def interrupted(value, *args):
        if value in ('first', 1, 3) or value == {'one'}:
            raise sqlite3.OperationalError('private data')
        return original(value, *args)

    with monkeypatch.context() as m:
        m.setattr(owner, method, interrupted)
        result = task.ingest(10000)
    assert result['errors'] and rig.ledger.cursor('first') == 9900
    assert rig.ledger.cursor('second') == 10000 and rig.ledger.totals()[2]['tokens'] == 14
    assert 'private data' not in caplog.text
    assert task.ingest(10100)['errors'] == 0
    assert rig.ledger.totals()[1]['tokens'] == rig.ledger.totals()[2]['tokens'] == 14


@pytest.mark.parametrize('operation', ['reconcile', 'ingest', 'prune_seen'])
@pytest.mark.parametrize('once', [False, True])
def test_one_failed_job_keeps_the_other_running_and_reports_until_recovered(
        tmp_path, monkeypatch, caplog, operation, once):
    path = tmp_path / 'pulse'
    monkeypatch.setenv('TOKEN_DEALER_HEALTH_FILE', str(path))
    stop, observations = [], []
    now = [1234.0]

    def advance(_):
        observations.append(heartbeat.problem(path))
        now[0] += 61
        if len(observations) == 2:
            stop[0]()

    monkeypatch.setattr(worker, 'signal', SimpleNamespace(SIGTERM=15, signal=lambda sig, cb: stop.append(cb)))
    monkeypatch.setattr(worker, 'time', SimpleNamespace(time=lambda: now[0], sleep=advance))
    counts = dict(reconcile=dict(opened=0, closed=0, errors=0), ingest=dict(new=0, errors=0), prune_seen=None)
    jobs = {name: Mock(return_value=value) for name, value in counts.items()}
    jobs[operation].side_effect = [sqlite3.OperationalError('private detail'), counts[operation]]
    daemon = SimpleNamespace(ledger=SimpleNamespace(prune_seen=jobs['prune_seen']), overlap=60,
                             reconcile=jobs['reconcile'], ingest=jobs['ingest'])
    args = SimpleNamespace(once=once, reconcile_every=30, ingest_every=60)
    assert worker.run(daemon, args) == int(once)
    assert 'private detail' not in caplog.text
    assert jobs['reconcile'].call_count == jobs['ingest'].call_count == (1 if once else 2)
    if once:
        assert not path.exists()
    else:
        assert 'reported errors' in observations[0] and not observations[1]
        assert jobs['prune_seen'].call_count == (2 if operation == 'prune_seen' else 1)


def test_lost_reply_to_freezing_the_old_key_rechecks_the_teacher_decision(svc, monkeypatch):
    service, proxy, task, aid, kid = classroom(svc, now=during)
    ordinary = proxy.block_key

    def lose_reply(token):
        ordinary(token)
        raise ProxyUnavailable('confirmation lost')

    with monkeypatch.context() as m:
        m.setattr(proxy, 'block_key', lose_reply)
        with pytest.raises(ProxyUnavailable):
            service.rotate_key(aid, 'student', now=during)
    assert service.store.get_current_key(aid, 'student')['id'] == kid
    assert proxy.names().count('delete_keys') == 1
    assert task.reconcile(during)['errors'] == 0
    assert proxy.names().count('unblock_key') == 1
    assert task.store.get_sync_state(f'key:{kid}')['applied'] == 'open'


@pytest.fixture
def institution(svc, monkeypatch):
    from lamb.token_dealer import wiring

    service, proxy, task, aid, kid = classroom(svc, now=during)
    other = another_class(service)
    with closing(service.store._conn()) as conn, conn:
        conn.execute("CREATE TABLE T_lti_activities (id INTEGER PRIMARY KEY, resource_link_id TEXT UNIQUE, "
                     "organization_id INTEGER, activity_type TEXT, status TEXT)")
        # Classes from before setup actors were recorded spend from their stored billing address.
        conn.execute("CREATE TABLE T_lms_activities (activity_id INTEGER, organization_id INTEGER, "
                     "configured_by INTEGER, owner_id INTEGER)")
        conn.execute("CREATE TABLE T_lti_creators (creator_user_id INTEGER, organization_id INTEGER, identity_id INTEGER)")
        conn.executemany("INSERT INTO T_lti_activities VALUES (NULL, ?, 1, 'llm_access', 'active')",
                         [('class',), ('class-2',)])
    database = service.store.db
    monkeypatch.setattr(wiring, 'db', lambda: database)
    monkeypatch.setattr(proxy, 'list_models', lambda: ['m'], raising=False)
    task.store = wiring.store()
    service.store = wiring.store()
    proxy.calls.clear()
    return SimpleNamespace(service=service, task=task, aid=aid, kid=kid, other=other, proxy=proxy)


def change_link(school, sql="UPDATE T_lti_activities SET status='disabled'"):
    with closing(school.task.store._conn()) as conn, conn:
        conn.execute(sql + " WHERE resource_link_id='class'")


@pytest.mark.parametrize('operation', ["DELETE FROM T_lti_activities",
                                       "UPDATE T_lti_activities SET status='disabled'",
                                       "UPDATE T_lti_activities SET organization_id=2",
                                       "UPDATE T_lti_activities SET activity_type='chat'"])
def test_worker_closes_keys_on_unavailable_link_and_refuses_new_keys(institution, operation):
    from lamb.token_dealer.settings import SettingsError

    s = institution
    change_link(s, operation)
    assert s.task.reconcile(during) == dict(opened=0, closed=1, errors=0)
    assert s.task.store.get_sync_state(f'key:{s.kid}')['applied'] == 'closed'
    assert s.task.store.get_sync_state(f'key:{s.other}')['applied'] == 'open'
    assert s.task.reconcile(during) == dict(opened=0, closed=0, errors=0)
    for operation in (lambda: s.service.issue_key(s.aid, 'new', now=during),
                      lambda: s.service.rotate_key(s.aid, 'student', now=during)):
        with pytest.raises(SettingsError, match='not active'):
            operation()
    s.service.apply_now(s.aid, now=during)
    assert s.proxy.names() == ['block_key']


def test_reopening_uses_the_current_timetable_and_preserves_a_teacher_block(institution):
    s = institution
    change_link(s)
    s.task.reconcile(during)
    change_link(s, "UPDATE T_lti_activities SET status='active'")
    assert s.task.reconcile(after) == dict(opened=0, closed=1, errors=0)  # second class only
    assert s.task.reconcile(during) == dict(opened=2, closed=0, errors=0)
    change_link(s)
    s.service.block_student(s.kid, now=during)
    change_link(s, "UPDATE T_lti_activities SET status='active'")
    assert s.task.reconcile(during) == dict(opened=0, closed=0, errors=0)
    assert s.task.store.get_sync_state(f'key:{s.kid}')['applied'] == 'closed'


def test_worker_rechecks_the_course_link_under_the_key_lock(institution, monkeypatch):
    s = institution
    s.task.reconcile(after)
    before = s.task.store.reconcile_candidates()
    change_link(s)
    monkeypatch.setattr(s.task.store, 'reconcile_candidates', lambda: before)
    assert s.task.reconcile(during) == dict(opened=1, closed=0, errors=0)
    assert s.task.store.get_sync_state(f'key:{s.kid}')['applied'] == 'closed'


@pytest.mark.parametrize('rotate', [False, True])
def test_course_disabled_while_issuing_a_secret_rolls_back_issuance(institution, monkeypatch, rotate):
    from lamb.token_dealer.store import KeyChanged

    s = institution
    make = s.proxy.generate_key

    def change_during_issue(*args, **kwargs):
        result = make(*args, **kwargs)
        change_link(s)
        return result

    monkeypatch.setattr(s.proxy, 'generate_key', change_during_issue)
    with pytest.raises(KeyChanged):
        if rotate:
            s.service.rotate_key(s.aid, 'student', now=during)
        else:
            s.service.issue_key(s.aid, 'new', now=during)
    assert s.task.store.get_current_key(s.aid, 'new') is None
    assert s.task.store.get_current_key(s.aid, 'student')['id'] == s.kid
    assert s.proxy.names().count('delete_keys') == 1
    s.task.reconcile(during)
    assert s.task.store.get_sync_state(f'key:{s.kid}')['applied'] == 'closed'
    assert 'unblock_key' not in s.proxy.names()


@pytest.mark.parametrize(('field', 'value'), [
    ('schedule_json', '{'),
    ('schedule_json', ''),
    ('schedule_json', '{"mode":"weekly","weekly":[]}'),
    ('schedule_json', '{"timezone":"unknown/zone"}'),
    ('models_json', '[]'),
    ('models_json', '["  "]'),
    ('models_json', 'unreadable'),
    ('schedule_json', '{"slot_minutes":-1}'),
])
def test_teacher_can_repair_class_without_an_implicit_opening(env, field, value):
    from starlette.requests import Request
    from lamb.token_dealer import lti, wiring
    from lamb.token_dealer.settings import SettingsError

    req = Request({'type': 'http', 'method': 'POST', 'path': '/course', 'headers': [], 'query_string': b''})
    aid = configure(env, pool_tokens='50000', slot_tokens='2000')['id']
    svc = wiring.service()
    kid = svc.issue_key(aid, 'student', now=during)['key_id']
    with closing(env.store._conn()) as conn, conn:
        conn.execute(f'UPDATE T_token_dealer_activities SET {field}=? WHERE id=?', (value, aid))
    env.proxy.calls.clear()
    teacher = lti.make_token({'type': 'manage', 'activity_id': aid, 'lms_user_id': 'teacher-1'})
    student = {'type': 'student', 'activity_id': aid, 'lms_user_id': 'student'}
    as_student = lti.make_token(student)
    page = lti._manage(req, teacher).body.decode()
    assert 'Check the timetable and models' in page and 'Change limits and timetable' in page
    assert not re.search(r'<input [^>]*value="always"[^>]*checked', page)
    assert 'form method="POST" action="override"' not in page
    learner = lti._student_context(req, as_student, student).body.decode()
    assert 'Closed now' in learner and 'Ask your instructor to check' in learner
    assert 'action="issue"' not in learner and 'Connect a tool' not in learner
    with pytest.raises(SettingsError, match='instructor'):
        svc.issue_key(aid, 'new-student', now=during)
    with pytest.raises(SettingsError, match='instructor'):
        svc.rotate_key(aid, 'student', now=during)
    assert not env.proxy.calls
    # A missing mode on a repair form must not silently select "always".
    result = env.client.post(lti.PREFIX + '/configure', data={
        'token': teacher, 'timezone': 'UTC', 'pool_tokens': '50000', 'slot_tokens': '2000',
        'models': 'course-model'}, follow_redirects=False)
    assert result.status_code in (303, 400, 422)
    assert env.store.get_activity(aid)['invalid_controls'] and not env.proxy.calls
    assert env.store.get_activity(aid)['pool_tokens'] == 50000
    assert svc.apply_now(aid, now=during)['closed'] == 1
    assert env.proxy.names() == ['block_key']
    result = env.client.post(lti.PREFIX + '/configure', data={
        'token': teacher, 'timezone': 'UTC', 'pool_tokens': '50000', 'slot_tokens': '2000',
        'mode': 'always', 'models': 'course-model'}, follow_redirects=False)
    assert result.status_code == 303
    assert not env.store.get_activity(aid).get('invalid_controls')
    assert not any('Check the timetable' in w for w in svc.warnings(aid))
    assert env.store.get_current_key(aid, 'student')['id'] == kid
    assert env.store.get_sync_state(f'key:{kid}')['applied'] == 'open'
    assert 'Replace my key' in lti._student_context(req, as_student, student).body.decode()


@pytest.mark.parametrize('rotate', [False, True])
def test_timetable_became_unreadable_during_issuance(institution, monkeypatch, rotate):
    from lamb.token_dealer.store import KeyChanged

    s = institution
    issue = s.proxy.generate_key

    def go_offline(*args, **kwargs):
        result = issue(*args, **kwargs)
        with closing(s.task.store._conn()) as conn, conn:
            conn.execute("UPDATE T_token_dealer_activities SET schedule_json='{' WHERE id=?", (s.aid,))
        return result

    monkeypatch.setattr(s.proxy, 'generate_key', go_offline)
    with pytest.raises(KeyChanged):
        if rotate:
            s.service.rotate_key(s.aid, 'student', now=during)
        else:
            s.service.issue_key(s.aid, 'new', now=during)
    assert s.task.store.get_current_key(s.aid, 'new') is None
    assert s.task.store.get_current_key(s.aid, 'student')['id'] == s.kid
    assert 'delete_keys' in s.proxy.names()
    s.task.reconcile(during)
    assert s.task.store.get_sync_state(f'key:{s.kid}')['applied'] == 'closed'


@pytest.mark.parametrize(('previous', 'expected'), [('open', 'auto'), ('closed', 'closed'), ('auto', 'auto')])
def test_repair_respects_new_opening_date_and_an_explicit_closure(svc, previous, expected):
    service, proxy, task, aid, kid = classroom(svc, now=during)
    with closing(task.store._conn()) as conn, conn:
        conn.execute("UPDATE T_token_dealer_activities SET override=?, schedule_json='{' WHERE id=?", (previous, aid))
    assert task.reconcile(during)['closed'] == 1
    assert task.desired(task.store.get_activity(aid), task.store.get_key(kid), during) == 'closed'
    # A specific date chosen in the recovery form must not be overridden by
    # a previous Open now. A teacher's explicit closure stays in force.
    future = {'mode': 'always', 'from': '2090-10-10'}
    service.configure_activity(1, 'class', 'teacher', ['m'], future, slot_tokens=4000)
    assert task.store.get_activity(aid)['override'] == expected
    assert task.store.get_sync_state(f'key:{kid}')['applied'] == 'closed'


def test_the_gateway_follows_a_model_chosen_while_the_default_was_applied(institution, monkeypatch):
    from dataclasses import replace
    s = institution
    settings = replace(s.task.settings_for(1), models=['m', 'chosen'], default_model='m')
    s.task.settings_for = lambda org: settings
    monkeypatch.setattr(s.proxy, 'list_models', lambda: ['m', 'chosen'], raising=False)
    s.task.store.update_activity(s.aid, models=['withdrawn'])
    team = s.task.store.get_activity(s.aid)['proxy_team_id']
    at_gateway, update = [], s.proxy.update_team

    def teacher_saves_first(team_id, **fields):
        update(team_id, **fields)
        if team_id == team:
            if not at_gateway:
                s.task.store.update_activity(s.aid, models=['chosen'])
            at_gateway.append(fields['models'])

    monkeypatch.setattr(s.proxy, 'update_team', teacher_saves_first)
    assert s.task.reconcile(during)['errors'] == 1
    assert s.task.store.get_activity(s.aid)['models'] == ['chosen']
    assert at_gateway == [['m'], ['chosen']]
