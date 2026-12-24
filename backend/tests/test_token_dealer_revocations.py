"""An instructor can retire a key without erasing unreported use or retrying by hand."""
import sqlite3

import pytest

from lamb.token_dealer import lti
from lamb.token_dealer.proxy_client import ProxyError, ProxyUnavailable
from lamb.token_dealer.settings import SettingsError
from lamb.token_dealer.worker import Worker
from tests.test_token_dealer import store, svc, log  # noqa: F401
from tests.test_token_dealer_lti import management_return, env, configure, PREFIX  # noqa: F401


def _course(svc):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'lab', 'teacher', ['m'], {}, total_tokens=7000)
    kid = service.issue_key(aid, 'student')['key_id']
    proxy.spend_by_key['hash-1'] = 0.0065
    return service, proxy, aid, kid


def _worker(s):
    return Worker(s.store, s.ledger, s.settings_for, s.client_for)


def test_balance_retained_even_if_gateway_log_is_late(svc):
    service, proxy, aid, kid = _course(svc)
    assert service.revoke_key(kid)
    assert service.revoke_key(kid) and proxy.names().count('delete_keys') == 1
    assert service.ledger.billed(aid) == {kid: 6500}
    assert service.store.get_key(kid)['status_reason'] == 'instructor'
    with pytest.raises(SettingsError, match='restore access'):
        service.issue_key(aid, 'student')
    assert service.restore_access(aid, kid)
    service.issue_key(aid, 'student')
    assert [a[5] for name, a, _ in proxy.calls if name == 'generate_key'] == [.007,.0005]
    service.ledger.record([log('late', 'hash-1', p=6600, c=0)], service.store.key_index())
    assert _worker(service).reconcile()['errors'] == 0
    assert ('update_key', ('hash-2',), {'max_budget':.0004}) in proxy.calls


@pytest.mark.parametrize('point', ['block_key','key_info','delete_keys','freeze_spend','bad_balance'])
def test_retirement_retries_and_blocks_stale_controls(svc, monkeypatch, point):
    service, proxy, aid, kid = _course(svc)
    next_id = service.issue_key(aid, 'another')['key_id']
    with monkeypatch.context() as m:
        def fail(*args):
            if point == 'freeze_spend':
                raise sqlite3.OperationalError('disk busy')
            raise ProxyUnavailable('disconnected')
        if point == 'bad_balance':
            m.setattr(proxy, 'key_info', lambda token:{'spend':None})
        else:
            m.setattr(service.ledger if point == 'freeze_spend' else proxy, point, fail)
        assert not service.revoke_key(kid)
        assert _worker(service).reconcile()['errors'] == 1
        assert service.store.get_key(kid)['status'] == 'blocked'
        assert not service.restore_access(aid, kid)
        service.unblock_student(kid)
        service.block_student(kid)
        assert [x['id'] for x in service.store.pending_revocations()] == [kid]
        service.apply_now(aid)
        assert 'unblock_key' not in proxy.names()
        assert 'delete_keys' not in proxy.names()
        assert service.store.get_key(next_id)['status'] == 'active'
        for method in (service.issue_key,service.rotate_key):
            with pytest.raises(SettingsError, match='removal'):
                method(aid, 'student')
    assert _worker(service).reconcile()['errors'] == 0
    assert service.ledger.billed(aid)[kid] == 6500
    assert not service.store.pending_revocations()
    assert service.store.get_key(kid)['status'] == 'revoked'
    with pytest.raises(SettingsError, match='restore access'):
        service.issue_key(aid, 'student')
    assert service.store.get_key(next_id)['status'] == 'active'


def test_lost_reply_to_delete_is_safe_on_restart(svc,monkeypatch):
    s, proxy, aid, kid = _course(svc)
    def unavailable(*a):
        raise ProxyUnavailable('after delete')
    def missing(*a):
        raise ProxyError(404,'already removed')
    monkeypatch.setattr(proxy, 'delete_keys', unavailable)
    assert not s.revoke_key(kid)
    monkeypatch.setattr(proxy, 'block_key', missing)
    monkeypatch.setattr(proxy, 'delete_keys', missing)
    assert _worker(s).reconcile()['errors'] == 0
    assert s.store.get_key(kid)['status'] == 'revoked'
    assert s.ledger.billed(aid)[kid] == 6500


def test_outage_is_visible_and_cannot_be_cancelled_by_an_old_form(env,monkeypatch):
    a=configure(env, pool_tokens='50000', total_tokens='5000')
    teacher=lti.make_token({'type':'manage','activity_id':a['id'],'lms_user_id':'teacher-1'})
    student=lti.make_token({'type':'student','activity_id':a['id'],'lms_user_id':'learner'})
    issue={'token':student, 'accept':lti.NOTICE_VERSION}
    env.client.post(PREFIX+'/issue', data=issue)
    key=env.store.get_current_key(a['id'],'learner')
    def unavailable(*a):
        raise ProxyUnavailable('offline')
    monkeypatch.setattr(env.proxy,'block_key',unavailable)
    form={'token':teacher,'key_id':key['id'],'action':'revoke'}
    response=management_return(env.client, '/student-action', form)
    assert 'gateway may still accept' in response.text
    page=env.client.post(PREFIX+'/students',data={'token':teacher}).text
    assert 'Revocation pending' in page and 'value="unblock"' not in page
    page=env.client.post(PREFIX+'/student', data={'token':student}).text
    assert 'requested removal' in page and 'Replace my key' not in page
    assert env.client.post(PREFIX+'/student-action',data={**form,'action':'unblock'}).status_code==409
    assert env.client.post(PREFIX+'/student-action',data={**form,'action':'restore'}).status_code==409
    for invalid in ({'action':'wrong'},{'key_id':'abc'},{'key_id':'9'*50}):
        assert env.client.post(PREFIX+'/student-action',data={**form,**invalid}).status_code==400
