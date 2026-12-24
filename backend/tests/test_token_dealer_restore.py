"""An instructor can restore access to one activity, never the retired secret (#550)."""
import pytest

from lamb.token_dealer import lti, wiring
from lamb.token_dealer.service import AllocationError
from lamb.token_dealer.settings import SettingsError
from lamb.token_dealer.store import KeyChanged
from tests.test_token_dealer import store, svc  # noqa: F401
from tests.test_token_dealer_interval import lab  # noqa: F401
from tests.test_token_dealer_lti import management_return, configure, env, PREFIX  # noqa: F401


def _launch(env):
    aid = configure(env, pool_tokens='50000', total_tokens='7000')['id']
    teacher = lti.make_token({'type': 'manage', 'activity_id': aid, 'lms_user_id': 'teacher-1'})
    student = lti.make_token({'type': 'student', 'activity_id': aid, 'lms_user_id': 'learner',
                              'name': 'Sample learner'})
    issue = {'token': student, 'accept': lti.NOTICE_VERSION}
    assert 'sk-secret-1' in env.client.post(PREFIX + '/issue', data=issue).text
    key = env.store.get_current_key(aid, 'learner')
    env.proxy.spend_by_key[key['proxy_token']] = 0.0065
    return aid, {'token': teacher, 'key_id': key['id']}, issue


@pytest.mark.parametrize('block_first', [False, True])
def test_teacher_restores_access_then_student_requests_a_new_key(env, block_first):
    aid, manage, issue = _launch(env)
    client = env.client

    def action(name):
        return management_return(client, '/student-action', {**manage, 'action': name})

    if block_first:
        assert action('block').status_code == 200
    summary = action('revoke')
    assert summary.status_code == 200
    assert '0 current keys' in summary.text and '6,500' in summary.text
    assert 'Sample learner' not in summary.text and 'value="restore"' not in summary.text
    details = client.post(PREFIX + '/students', data={'token': manage['token']}).text
    assert 'Sample learner' in details and 'Restore access' in details
    assert 'name="action" value="unblock"' not in details and 'name="action" value="revoke"' not in details
    page = client.post(PREFIX + '/student', data={'token': issue['token']}).text
    assert 'revoked' in page and 'restore access' in page and '<dd>500 tokens</dd>' in page
    assert 'Get my key' not in page and 'Replace my key' not in page and 'Connect a tool' not in page
    for form in (issue, {**issue, 'rotate': '1', 'current_key': manage['key_id']}):
        retry = client.post(PREFIX + '/issue', data=form).text
        assert 'sk-secret-' not in retry and 'restore access' in retry
    assert env.proxy.n == 1
    assert action('unblock').status_code == 404
    assert client.post(PREFIX + '/student-action', data={**manage, 'action': 'restore',
                                                         'token': issue['token']}).status_code == 403
    assert action('restore').status_code == 200
    assert env.store.get_current_key(aid, 'learner') is None
    assert env.store.get_key(manage['key_id'])['status'] == 'revoked'
    assert 'unblock_key' not in env.proxy.names() and env.proxy.n == 1
    page = client.post(PREFIX + '/student', data={'token': issue['token']}).text
    assert 'Get my key' in page and '<dd>500 tokens</dd>' in page and 'Replace my key' not in page
    assert 'accept the notice' in client.post(PREFIX + '/issue', data={'token': issue['token']}).text
    issued = client.post(PREFIX + '/issue', data=issue).text
    assert 'sk-secret-2' in issued and 'sk-secret-1' not in issued
    assert [args[5] for name, args, _ in env.proxy.calls if name == 'generate_key'] == [.007, .0005]
    assert env.store.get_current_key(aid, 'learner')['id'] != manage['key_id']
    details = client.post(PREFIX + '/students', data={'token': manage['token']}).text
    assert details.count('Sample learner') == 1 and 'value="restore"' not in details


def test_restore_form_is_specific_to_activity_and_latest_revocation(env):
    aid, manage, issue = _launch(env)
    service = wiring.service()
    other, _ = service.configure_activity(1, 'another', 't@x.edu', ['course-model'], {},
                                          pool_tokens=40000, total_tokens=7000)
    other_key = service.issue_key(other, 'learner')['key_id']
    neighbor = service.issue_key(aid, 'neighbor')['key_id']

    def restore(kid):
        return env.client.post(PREFIX + '/student-action', data={**manage, 'key_id': kid, 'action': 'restore'})

    assert restore(manage['key_id']).status_code == 409
    service.revoke_key(manage['key_id'])
    assert service.store.get_current_key(other, 'learner')['id'] == other_key
    assert service.store.get_current_key(aid, 'neighbor')['id'] == neighbor
    service.revoke_key(other_key)
    assert restore(other_key).status_code == 404
    assert restore(manage['key_id']).status_code == 200
    second = service.issue_key(aid, 'learner')['key_id']
    service.revoke_key(second)
    assert restore(manage['key_id']).status_code == 409
    for course in (other, aid):
        with pytest.raises(SettingsError, match='restore access'):
            service.issue_key(course, 'learner')
    assert restore(second).status_code == 200
    assert 'Copy your key now' in env.client.post(PREFIX + '/issue', data=issue).text
    assert service.store.get_current_key(aid, 'learner')['id'] != second


def test_restoration_never_refills_a_spent_total_or_reopens_a_closed_class(svc):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'course', 'teacher', ['m'], {}, total_tokens=7000)
    kid = service.issue_key(aid, 'learner')['key_id']
    proxy.spend_by_key['hash-1'] = .007
    service.revoke_key(kid)
    assert service.restore_access(aid, kid)
    with pytest.raises(AllocationError, match='used the total'):
        service.issue_key(aid, 'learner')
    another = service.issue_key(aid, 'another')['key_id']
    service.revoke_key(another)
    service.set_override(aid, 'closed')
    assert service.restore_access(aid, another)
    service.issue_key(aid, 'another')
    assert proxy.names()[-2:] == ['generate_key', 'block_key']


def test_restoring_access_preserves_the_current_slot_until_its_reset(lab):
    lab.add('current-slot', 'hash-1', 1500)
    assert lab.service.revoke_key(lab.kid)
    assert lab.service.restore_access(lab.aid, lab.kid)
    lab.service.issue_key(lab.aid, 'student', now=lab.now)
    assert lab.changes() == [('hash-2', .0005)]
    lab.worker.reconcile(lab.after)
    assert lab.changes()[-1] == ('hash-2', .002)


def test_no_fresh_key_offered_when_restored_but_out_of_tokens(env):
    aid, manage, issue = _launch(env)
    env.proxy.spend_by_key['hash-1'] = .007
    for action in ('revoke', 'restore'):
        assert env.client.post(PREFIX + '/student-action', data={**manage, 'action': action}).status_code == 200
    page = env.client.post(PREFIX + '/student', data={'token': issue['token']}).text
    assert 'used the total' in page and 'Get my key' not in page
    assert 'used the total' in env.client.post(PREFIX + '/issue', data=issue).text
    assert env.store.get_current_key(aid, 'learner') is None and env.proxy.n == 1


def test_teacher_revocation_during_replacement_still_requires_restore(svc, monkeypatch):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'course', 'teacher', ['m'], {}, total_tokens=7000)
    kid = service.issue_key(aid, 'learner')['key_id']
    generate = proxy.generate_key

    def interleave(*args):
        pending = generate(*args)
        assert service.revoke_key(kid)
        return pending

    monkeypatch.setattr(proxy, 'generate_key', interleave)
    with pytest.raises(KeyChanged):
        service.rotate_key(aid, 'learner', expected_key_id=kid)
    assert service.store.get_current_key(aid, 'learner') is None
    assert ('delete_keys', (['hash-2'],), {}) in proxy.calls
    with pytest.raises(SettingsError, match='restore access'):
        service.issue_key(aid, 'learner')


@pytest.mark.parametrize('restore_in_between', [False, True])
def test_an_older_issue_cannot_commit_after_an_instructor_revocation(svc, monkeypatch, restore_in_between):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'course', 'teacher', ['m'], {}, total_tokens=7000)
    save = service.store.create_key

    def interleave(*args, **kwargs):
        kid = save(aid, 1, 'learner', 'ref', 'prefix', 'other-request')
        proxy.spend_by_key['other-request'] = .0065
        assert service.revoke_key(kid)
        if restore_in_between:
            assert service.restore_access(aid, kid)
        return save(*args, **kwargs)

    monkeypatch.setattr(service.store, 'create_key', interleave)
    with pytest.raises(KeyChanged):
        service.issue_key(aid, 'learner')
    assert service.store.get_current_key(aid, 'learner') is None
    assert ('delete_keys', (['hash-1'],), {}) in proxy.calls
    monkeypatch.setattr(service.store, 'create_key', save)
    if restore_in_between:
        service.issue_key(aid, 'learner')
        assert [args[5] for name, args, _ in proxy.calls if name == 'generate_key'][-1] == .0005
    else:
        with pytest.raises(SettingsError, match='restore access'):
            service.issue_key(aid, 'learner')
