"""Course and model totals for #543. Separate LTI installations and organizations."""
import csv
from contextlib import closing
from decimal import Decimal
import io
import json

import pytest

from lamb.token_dealer import lti, wiring
from lamb.token_dealer.reporting import usage_report
from tests.test_token_dealer import log, svc, store, SETTINGS  # noqa: F401
from tests.test_token_dealer_lti import env, configure, LTI_ACTIVITY, PREFIX  # noqa: F401


def _catalog(store):
    with closing(store.db.get_connection()) as c, c:
        c.execute('INSERT INTO T_organizations VALUES (2)')
        c.execute('CREATE TABLE T_lti_activities (resource_link_id, organization_id, lms_origin, '
                  'lms_scope, context_id, context_title, activity_type)')
        c.execute('CREATE TABLE T_model_pricing(provider, model_name, input_per_1m, output_per_1m)')
        c.executemany('INSERT INTO T_model_pricing VALUES(?,?,?,?)', [
            ('token-dealer:1', 'course-model', 2, 4), ('token-dealer:2', 'course-model', 10, 10),
            ('openai', 'not-priced-here', 1, 2), ('token-dealer:1', 'local', 0, 0),
            ('token-dealer:1', 'invalid', -1, 2)])
        for i, origin in enumerate(('host A', 'host A', 'host B', '', '', 'host A'), 1):
            c.execute('INSERT INTO T_lti_activities VALUES(?,?,?,?,?,?,?)',
                      (str(i), 2 if i == 6 else 1, origin, json.dumps(['1.1' if i == 1 else '1.3', origin]),
                       '43', 'Same course', 'llm_access'))
    for i in range(1, 7):
        oid = 2 if i == 6 else 1
        aid = store.create_activity(resource_link_id=str(i), organization_id=oid, context_id='43',
                                    context_title='Same course', activity_name=f'Lab {i}', owner_email='t@example.edu',
                                    models=['course-model'], total_tokens=5000)
        store.create_key(aid, oid, f'learner{i}', f'user-ref{i}', f'prefix{i}', f'proxy-key{i}',
                         user_name='Private learner', user_email='secret@example.edu')
        if i == 5:
            store.update_activity(aid, status='archived')


def test_same_course_names_across_schools_and_installations(svc):
    service, _ = svc
    store, ledger = service.store, service.ledger
    _catalog(store)
    ledger.record([log(str(i), f'proxy-key{i}', p=i*100, c=0) for i in range(1, 7)] +
                  [log('failure', 'proxy-key1', status='failure')], store.key_index())
    result = usage_report(service, ledger, 1, SETTINGS)
    assert [c['used'] for c in result['courses']] == [300, 300, 400, 500]
    assert [c['grouped'] for c in result['courses']] == [True, True, False, False]
    assert [a['name'] for a in result['courses'][0]['activities']] == ['Lab 1', 'Lab 2']
    assert result['used'] == 1500 and result['failed'] == 1 and result['ok'] == 5
    assert Decimal(result['estimated_usd']) == Decimal('0.003')
    assert result['teachers'][0]['used'] == 1000 and result['teachers'][0]['allocated'] == 20000
    assert result['models'][0]['used'] == 1500
    for private in ('Private learner', 'secret@', 'user-ref', 'prefix', 'proxy-key', 'Lab 6', 'learner1'):
        assert private not in json.dumps(result)
    other = usage_report(service, ledger, 2, SETTINGS)
    assert other['used'] == 600 and Decimal(other['estimated_usd']) == Decimal('0.006')


@pytest.mark.parametrize('alias, expected', [('not-priced-here', None), ('invalid', None), ('', None), ('local', '0')])
def test_pricing_requires_an_explicit_valid_school_alias(svc, alias, expected):
    service, _ = svc
    _catalog(service.store)
    service.ledger.record([{**log('one', 'proxy-key1'), 'model_group': alias},
                           log('two', 'proxy-key1')], service.store.key_index())
    report = usage_report(service, service.ledger, 1, SETTINGS)
    assert report['used'] == 30
    assert next(m for m in report['models'] if m['name'] == alias)['estimated_usd'] == expected
    assert (report['estimated_usd'] is None) == (expected is None)


def test_late_usage_replaces_unattributed_tokens_without_double_count(svc):
    service, _ = svc
    store, ledger = service.store, service.ledger
    _catalog(store)
    old = store.get_current_key(1, 'learner1')['id']
    store.create_key(1, 1, 'learner1', 'user-ref1', 'new-prefix', 'new-hash', replaces=old)
    ledger.freeze_spend(old, 1, 30)
    ledger.record([log('old1', 'proxy-key1'), log('new', 'new-hash')], store.key_index())
    report = usage_report(service, ledger, 1, SETTINGS)
    assert report['pending'] == 15 and report['used'] == 45 and report['estimated_usd'] is None
    assert report['teachers'][0]['activities'][0]['students'] == 1
    ledger.record([log('old2', 'proxy-key1')], store.key_index())
    report = usage_report(service, ledger, 1, SETTINGS)
    assert report['pending'] == 0 and report['used'] == 45
    assert Decimal(report['estimated_usd']) == Decimal('0.00012')


def _course(env):
    a = configure(env, pool_tokens='50000', total_tokens='5000', slot_tokens='2000')
    teacher = lti.make_token({'type': 'manage', 'activity_id': a['id'], 'lms_user_id': 'teacher-1'})
    student = lti.make_token({'type': 'student', 'activity_id': a['id'], 'lms_user_id': 'learner1'})
    env.store.create_key(a['id'], 1, 'learner1', 'user-ref1', 'prefix1', 'hash1', user_name='Private learner')
    return a, teacher, student


def test_aggregate_first_near_limit_and_daily_csv(env):
    a, teacher, student = _course(env)
    ledger = wiring.ledger()
    ledger.record([log(str(i), 'hash1', start=f'2026-10-{i:02}T00:01:00Z', p=250, c=50)
                   for i in range(1, 16)] + [log('fail', 'hash1', status='failure')], env.store.key_index())
    # No other activity should appear in this LTI session even if a different id is posted.
    ledger.record([log('other', 'hash2', p=999999, c=1)], {'hash2': (200, 999, 1)})
    page = env.client.get(PREFIX + '/manage', params={'token': teacher})
    assert 'Private learner' not in page.text and 'prefix1' not in page.text
    assert '1 at or above 90%' in page.text
    assert '2026-10-15' in page.text and '2026-10-01' not in page.text
    details = env.client.post(PREFIX + '/students', data={'token': teacher})
    assert 'Private learner' in details.text and 'Total at least 90% used' in details.text
    for route in ('/students', '/usage.csv'):
        assert env.client.post(PREFIX + route, data={'token': student}).status_code == 403
        assert env.client.post(PREFIX + route, data={}).status_code == 403
    response = env.client.post(PREFIX + '/usage.csv', data={'token': teacher, 'activity_id': 999})
    assert response.headers['cache-control'] == 'no-store'
    assert 'attachment' in response.headers['content-disposition']
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 15 and sum(int(row['total_tokens']) for row in rows) == 4500
    assert rows[-1]['date_utc'] == '2026-10-01' and sum(int(row['failed_requests']) for row in rows) == 1
    assert all(value not in response.text for value in ('Private learner', 'prefix1', 'learner1', 'hash1', '999999'))


@pytest.mark.parametrize('modified', [None, {'organization_id': 2}, {'activity_type': 'chat'}])
def test_unlinked_or_reassigned_course_cannot_supply_a_stale_report(env, modified):
    _, teacher, _ = _course(env)
    env.store.db.get_lti_activity_by_resource_link = lambda rid: {**LTI_ACTIVITY, **modified} if modified else None
    for route in ('/students', '/usage.csv'):
        assert env.client.post(PREFIX + route, data={'token': teacher}).status_code == 404
    assert env.client.get(PREFIX + '/manage', params={'token': teacher}).status_code == 404
