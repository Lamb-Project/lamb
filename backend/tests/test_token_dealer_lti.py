"""LLM-access activity module (lamb-0.8): the module contract over token-dealer, and its pages."""
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from lamb.migrations import MigrationRunner
from lamb.token_dealer import lti, wiring
from lamb.token_dealer.ledger import UsageLedger
from lamb.token_dealer.service import TokenDealerService
from lamb.token_dealer.settings import Settings
from lamb.token_dealer.store import TokenDealerStore
from lamb.modules.base import LTIContext

from tests.test_token_dealer import Db, FakeProxy

SETTINGS = Settings(enabled=True, proxy_url='http://proxy', proxy_admin_key='k', public_url='https://llm.x/v1',
                    teacher_allowance_tokens=100000, models=['course-model'], timezone='Europe/Madrid')
LTI_ACTIVITY = {'id': 7, 'resource_link_id': 'rl-9', 'organization_id': 1, 'owner_email': 't@x.edu', 'owner_name': 'Teacher',
                'context_id': 'c1', 'context_title': 'Databases', 'activity_type': 'llm_access', 'status': 'active'}
PREFIX = '/lamb/v1/modules/llm_access'


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = Db(str(tmp_path / 'lamb.db'))
    with sqlite3.connect(db.path) as c:
        c.execute('CREATE TABLE T_organizations (id INTEGER PRIMARY KEY)')
        c.execute('INSERT INTO T_organizations VALUES (1)')
        MigrationRunner(db)._migration_33(c.cursor())
        MigrationRunner(db)._migration_57(c.cursor())
    db.get_lti_activity_by_resource_link = lambda rid: LTI_ACTIVITY if rid == 'rl-9' else None
    db.get_organization_by_id = lambda oid: {'name': 'Test organization'}
    from lamb import activity_access
    # This fixture has only gateway tables. test_activity_access exercises
    # actual role records, link binding and withdrawal through the LMS.
    monkeypatch.setattr(activity_access, 'current_instructor', lambda db, activity, subject, instance:
        activity['id'] == 7 and subject in {'teacher-1', 'covering-teacher'})
    store, proxy = TokenDealerStore(db), FakeProxy()
    settings = {'s': SETTINGS}
    monkeypatch.setattr(wiring, 'store', lambda: store)
    monkeypatch.setattr(wiring, 'settings_for', lambda org: settings['s'])
    monkeypatch.setattr(wiring, 'service', lambda: TokenDealerService(store, lambda o: settings['s'], lambda o: proxy, wiring.ledger()))
    monkeypatch.setattr(wiring, 'ledger', lambda: UsageLedger(tmp_path / 'usage.db'))
    from lamb.modules import llm_access
    mod = llm_access.LlmAccessModule.__new__(llm_access.LlmAccessModule)
    mod.db_manager = SimpleNamespace(get_lti_activity_by_resource_link=lambda rl: LTI_ACTIVITY if rl == 'rl-9' else None)
    app = FastAPI()
    app.include_router(lti.router, prefix=PREFIX)
    return SimpleNamespace(client=TestClient(app), store=store, proxy=proxy, module=mod, settings=settings)


def management_return(client, action, data):
    """Simulate the browser's form and one-use exchange after a management edit."""
    response = client.post(PREFIX + action, data=data, follow_redirects=False)
    if response.status_code != 303:
        return response
    location = response.headers["location"]
    assert location.startswith(PREFIX + "/manage#launch=") and "?" not in location
    code = location.split("#launch=")[1]
    result = client.post(PREFIX + "/start", data={"kind": "manage", "ticket": code})
    assert result.status_code == 200 and result.json()["token"]
    return client.post(PREFIX + "/manage", data=result.json())


def configure(env, **fields):
    env.module.on_activity_configured(7, {'resource_link_id': 'rl-9', 'configured_by_email': 't@x.edu',
                                          'activity_name': 'Databases', **fields})
    return env.store.get_activity_by_resource_link('rl-9')


def ctx(instructor):
    return LTIContext(resource_link_id='rl-9', lms_user_id='teacher-1' if instructor else 'stu-1', lms_email='x@x.edu',
                      username='u', display_name='Ana', roles='Instructor' if instructor else 'Learner',
                      is_instructor=instructor, context_id='c1', context_title='Databases')


def test_module_contract_and_availability(env):
    m = env.module
    assert m.name == 'llm_access' and m.requires_assistants is False and m.get_migrations() == []
    assert [f.name for f in m.get_setup_fields()] == ['title', 'pool_tokens', 'slot_tokens', 'total_tokens']
    assert m.enabled_for_org(1)
    env.settings['s'] = Settings(enabled=False)
    assert not m.enabled_for_org(1)


def test_setup_creates_the_activity_open_all_the_time_in_the_org_zone(env):
    a = configure(env, pool_tokens='50000', slot_tokens='2000')
    assert a['pool_tokens'] == 50000 and a['slot_tokens'] == 2000 and a['models'] == ['course-model']
    assert a['schedule'] == {'timezone': 'Europe/Madrid', 'mode': 'always', 'weekly': []}
    assert env.proxy.names() == ['create_team']
    url = env.module.configured_redirect('https://lamb.x', LTI_ACTIVITY, 'teacher-1', 't@x.edu')
    assert url.startswith('https://lamb.x/lamb/v1/modules/llm_access/manage#launch=')


@pytest.mark.parametrize('fields,status', [({'slot_tokens': '0'}, 400), ({'pool_tokens': 'lots', 'slot_tokens': '1'}, 400)])
def test_setup_errors_reach_the_setup_app_as_400(env, fields, status):
    with pytest.raises(HTTPException) as e:
        configure(env, **fields)
    assert e.value.status_code == status and env.store.get_activity_by_resource_link('rl-9') is None


def test_launches_go_to_the_module_pages(env):
    configure(env, pool_tokens='50000', slot_tokens='2000')
    assert env.module.on_instructor_launch(ctx(True)).headers['location'].startswith(PREFIX + '/manage#launch=')
    assert env.module.on_student_launch(ctx(False)).headers['location'].startswith(PREFIX + '/student#launch=')
    assert env.module.launch_user(LTI_ACTIVITY, 'u', 'Ana', 'stu-1').startswith(PREFIX + '/student#launch=')


def test_student_takes_a_key_once_after_the_notice(env):
    a = configure(env, pool_tokens='50000', slot_tokens='2000')
    t = lti.make_token({'type': 'student', 'activity_id': a['id'], 'lms_user_id': 'stu-1', 'lms_email': 's@x.edu', 'name': 'Ana'})
    assert 'Get my key' in env.client.post(PREFIX + '/student', data={'token': t}).text
    assert 'accept the notice' in env.client.post(PREFIX + '/issue', data={'token': t}).text
    r = env.client.post(PREFIX + '/issue', data={'token': t, 'accept': lti.NOTICE_VERSION})
    assert 'sk-secret-1' in r.text and 'ANTHROPIC_BASE_URL=https://llm.x' in r.text
    again = env.client.post(PREFIX + '/student', data={'token': t}).text
    assert 'sk-secret-1' not in again and 'Replace my key' in again
    assert env.module.get_dashboard_stats(LTI_ACTIVITY)['students_with_keys'] == 1


def test_instructor_pages_need_the_manage_token_and_change_every_key(env):
    a = configure(env, pool_tokens='50000', slot_tokens='2000')
    st = lti.make_token({'type': 'student', 'activity_id': a['id'], 'lms_user_id': 'stu-1'})
    env.client.post(PREFIX + '/issue', data={'token': st, 'accept': lti.NOTICE_VERSION})
    key = env.store.get_current_key(a['id'], 'stu-1')
    assert env.client.post(PREFIX + '/student-action', data={'token': st, 'key_id': key['id'], 'action': 'revoke'}).status_code == 403
    mt = lti.make_token({'type': 'manage', 'activity_id': a['id'], 'lms_user_id': 'teacher-1'})
    assert 'Change limits and timetable' in env.client.post(PREFIX + '/manage', data={'token': mt}).text
    env.client.post(PREFIX + '/student-action', data={'token': mt, 'key_id': key['id'], 'action': 'block'})
    assert env.store.get_key(key['id'])['status'] == 'blocked'
    assert ('block_key', (key['proxy_token'],), {}) in env.proxy.calls      # at once, not at the worker's next cycle
    r = env.client.post(PREFIX + '/configure', follow_redirects=False, data={
        'token': mt, 'models': 'course-model', 'mode': 'weekly', 'days': ['0'], 'start': '15:00', 'end': '17:00',
        'timezone': 'Europe/Madrid', 'pool_tokens': '60000', 'slot_tokens': '3000'})
    assert r.status_code == 303 and env.store.get_activity(a['id'])['slot_tokens'] == 3000
    assert [c for c in env.proxy.calls if c[0] == 'update_key'][0][2]['budget_limits'][0]['max_budget'] == 0.003


def test_allowance_follows_the_lms_email_not_the_synthetic_creator_address(env):
    a = configure(env, pool_tokens='50000', slot_tokens='2000', configured_by_email='lti_creator_org_1@lamb-lti.local',
                  lms_email=' Ana.Teacher@X.edu ')
    assert a['owner_email'] == 'ana.teacher@x.edu'
    # A later edit, by anybody, keeps the instructor whose allowance pays for the activity.
    assert configure(env, pool_tokens='50000', slot_tokens='2000', lms_email='')['owner_email'] == 'ana.teacher@x.edu'


def test_allowance_uses_the_creator_address_when_the_lms_sends_no_email(env):
    a = configure(env, pool_tokens='50000', slot_tokens='2000', lms_email='')
    assert a['owner_email'] == 't@x.edu'


def test_student_and_teacher_pages_keep_activity_usage_and_respect_blocks(env):
    a = configure(env, pool_tokens='50000', total_tokens='5000', lms_email='',
                  configured_by_email='lti_creator_123@lamb-lti.local')
    st = lti.make_token({'type': 'student', 'activity_id': a['id'], 'lms_user_id': 'stu-1'})
    mt = lti.make_token({'type': 'manage', 'activity_id': a['id'], 'lms_user_id': 'teacher-1'})
    issue = {'token': st, 'accept': lti.NOTICE_VERSION}
    env.client.post(PREFIX + '/issue', data=issue)
    key = env.store.get_current_key(a['id'], 'stu-1')
    env.proxy.spend_by_key[key['proxy_token']] = 0.0015
    response = env.client.post(PREFIX + '/issue', data={**issue, 'rotate': '1', 'current_key': key['id']})
    assert 'sk-secret-2' in response.text
    assert 'Left in this' in env.client.post(PREFIX + '/student', data={'token': st}).text
    teacher = env.client.post(PREFIX + '/manage', data={'token': mt}).text
    assert '1,500' in teacher and 'Failed' in teacher and 'Refused' not in teacher
    assert 'LMS did not supply a teacher email' in teacher
    old = {'token': mt, 'key_id': key['id'], 'action': 'unblock'}
    assert env.client.post(PREFIX + '/student-action', data=old).status_code == 404
    current = env.store.get_current_key(a['id'], 'stu-1')
    env.client.post(PREFIX + '/student-action', data={'token': mt, 'key_id': current['id'], 'action': 'block'})
    blocked = env.client.post(PREFIX + '/student', data={'token': st}).text
    assert 'instructor has blocked' in blocked and 'Replace my key' not in blocked
    for rotate in ('0', '1'):
        response = env.client.post(PREFIX + '/issue', data={**issue, 'rotate': rotate})
        assert 'instructor has blocked' in response.text and 'sk-secret-' not in response.text
    assert env.proxy.n == 2


def test_covering_instructor_can_open_and_close_without_changing_the_account(env):
    activity = configure(env, pool_tokens='50000', slot_tokens='2000')
    aid = activity['id']

    def enter(role):
        return lti.make_token({'type': role, 'activity_id': aid, 'lms_user_id': 'covering-teacher'})

    def set_state(token, value):
        return env.client.post(PREFIX + '/override', data={'token': token, 'override': value},
                               follow_redirects=False)

    teacher = enter('manage')
    assert 'Change limits and timetable' in env.client.post(PREFIX + '/manage', data={'token': teacher}).text
    assert set_state(teacher, 'closed').status_code == 303
    assert set_state(enter('student'), 'open').status_code == 403
    assert env.store.get_activity(aid)['override'] == 'closed'
    assert set_state(teacher, 'open').status_code == 303
    current = env.store.get_activity(aid)
    assert current['override'] == 'open'
    assert current['owner_email'] == activity['owner_email']
    assert current['slot_tokens'] == 2000
