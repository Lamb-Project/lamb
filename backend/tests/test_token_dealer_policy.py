"""Persist delivery of per-key limits and model changes with the teacher's edit."""
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from lamb.token_dealer import lti, wiring
from lamb.token_dealer.proxy_client import ProxyUnavailable
from lamb.token_dealer.store import TokenDealerStore
from lamb.token_dealer.worker import Worker
from tests.test_token_dealer import SETTINGS, store, svc
from tests.test_token_dealer_lti import management_return, configure, env, PREFIX


def worker_for(service):
    return Worker(TokenDealerStore(service.store.db), service.ledger, service.settings_for, service.client_for)


def test_partial_delivery_resumes_on_restart_without_rewriting_successful_keys(svc):
    service, proxy = svc
    service.settings_for = lambda _: replace(SETTINGS, models=['m', 'second'])
    aid, _ = service.configure_activity(1, 'course', 'teacher', ['m', 'second'], {}, total_tokens=5000)
    for name in ('one', 'two', 'three'):
        service.issue_key(aid, name)
    service.block_student(3)
    calls = []

    def update(key, **data):
        calls.append((key, data))
        if key == 'hash-2' and len(calls) == 2:
            raise ProxyUnavailable('private detail')

    proxy.update_key = update
    _, notices = service.configure_activity(1, 'course', 'teacher', ['m'], {}, total_tokens=2000)
    assert 'Waiting for the gateway' in notices[0]
    assert set(service.store.pending_policies(aid)) == {2}
    assert [key for key, _ in calls] == ['hash-1', 'hash-2', 'hash-3']
    assert ('block_key', ('hash-2',), {}) in proxy.calls
    assert 'private detail' not in service.store.get_sync_state('key:2')['last_error']
    assert worker_for(service).reconcile() == {'opened': 1, 'closed': 0, 'errors': 0}
    assert not service.store.pending_policies(aid)
    assert not service.warnings(aid)
    assert ('unblock_key', ('hash-3',), {}) not in proxy.calls
    worker_for(service).reconcile()
    assert [key for key, _ in calls] == ['hash-1', 'hash-2', 'hash-3', 'hash-2']
    assert all(body == {'models': ['m'], 'max_budget': 0.002, 'budget_limits': [{'budget_duration': '10m', 'max_budget': 0.1}]} for _, body in calls)


def test_policy_queue_and_activity_edit_roll_back_together(svc):
    service, _ = svc
    aid, _ = service.configure_activity(1, 'course', 'teacher', ['m'], {}, total_tokens=5000)
    service.issue_key(aid, 'student')
    with closing(service.store.db.get_connection()) as db, db:
        db.execute("""CREATE TRIGGER fail_queue BEFORE INSERT ON T_token_dealer_sync_state
                      WHEN NEW.object LIKE 'policy:%' BEGIN SELECT RAISE(ABORT, 'no room'); END""")
    with pytest.raises(sqlite3.IntegrityError, match='no room'):
        service.store.update_activity(aid, sync_key_policy=True, total_tokens=2000)
    assert service.store.get_activity(aid)['total_tokens'] == 5000
    assert not service.store.pending_policies(aid)


def test_changes_saved_before_interruption_are_replayed_and_revoked_keys_are_ignored(svc):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'course', 'teacher', ['m'], {}, total_tokens=5000)
    for student in ('one', 'two'):
        service.issue_key(aid, student)
    service.store.update_activity(aid, sync_key_policy=True, total_tokens=2000)
    service.revoke_key(2)
    assert set(service.store.pending_policies(aid)) == {1}
    proxy.calls.clear()
    worker_for(service).reconcile()
    assert proxy.calls == [('update_key', ('hash-1',), {'models': ['m'], 'max_budget': 0.002, 'budget_limits': [{'budget_duration': '10m', 'max_budget': 0.1}]})]
    assert not service.store.pending_policies(aid)


def test_late_old_reply_cannot_acknowledge_newer_policy(svc):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'course', 'teacher', ['m'], {}, total_tokens=5000)
    service.issue_key(aid, 'one')
    service.store.update_activity(aid, sync_key_policy=True, total_tokens=4000)
    old = service.store.pending_policies(aid)[1]
    service.store.update_activity(aid, sync_key_policy=True, total_tokens=2000)
    current = service.store.pending_policies(aid)[1]
    assert old != current
    assert service.store.finish_policy(1, current)
    assert not service.store.finish_policy(1, old)
    assert service.store.pending_policies(aid)[1] == current
    worker_for(service).reconcile()
    assert proxy.calls[-1][2]['max_budget'] == 0.002
    assert not service.store.pending_policies(aid)


def test_gateway_outage_and_failed_pause_keep_the_target_for_an_identical_save(svc):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'course', 'teacher', ['m'], {}, total_tokens=5000)
    service.issue_key(aid, 'one')
    proxy.fail.update({'block_key', 'update_key'})
    service.configure_activity(1, 'course', 'teacher', ['m'], {}, total_tokens=2000)
    assert len(service.store.pending_policies(aid)) == 1
    assert worker_for(service).reconcile()['errors'] == 1
    proxy.fail.clear()
    service.configure_activity(1, 'course', 'teacher', ['m'], {}, total_tokens=2000)
    assert proxy.calls[-1][2]['max_budget'] == 0.002
    assert not service.store.pending_policies(aid)


def test_pending_policy_is_visible_in_both_roles_and_disappears_after_recovery(env):
    aid = configure(env, pool_tokens='50000', slot_tokens='2000')['id']
    student = lti.make_token({'type':'student', 'activity_id':aid, 'lms_user_id':'stu-1'})
    teacher = lti.make_token({'type':'manage', 'activity_id':aid, 'lms_user_id':'teacher-1'})
    env.client.post(PREFIX + '/issue', data={'token':student, 'accept':lti.NOTICE_VERSION})
    env.proxy.fail.add('update_key')
    page = management_return(env.client, '/configure', {
        'token':teacher, 'models':'course-model', 'mode':'always', 'timezone':'Europe/Madrid',
        'pool_tokens':'50000', 'slot_tokens':'1500'
    })
    assert 'Saved in LAMB' in page.text and 'Awaiting gateway update' in page.text
    assert 'key may be paused' in env.client.post(PREFIX + '/student', data={'token':student}).text
    env.proxy.fail.clear()
    assert not worker_for(wiring.service()).reconcile()['errors']
    assert 'Awaiting gateway update' not in env.client.post(PREFIX + '/manage', data={'token':teacher}).text
    assert 'key may be paused' not in env.client.post(PREFIX + '/student', data={'token':student}).text
