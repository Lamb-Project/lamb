"""Shared assistants do not convey ownership or student-data access to activities (#565)."""
import json
from types import SimpleNamespace, MethodType
from urllib.parse import urlparse, parse_qs

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from lamb import activity_access as access, lti_router
from lamb.auth_context import AuthContext, get_auth_context
from lamb.database_manager import LambDatabaseManager
from lamb.lti_activity_manager import LtiActivityManager
from creator_interface import activities_router as catalogue
from lamb.modules.file_evaluation import router as fe
from tests.test_lti_onboarding import FakeDb, ORG_A, ORG_B, INSTANCE


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = FakeDb(tmp_path / 'activities.db')
    users = [db.create_lti_creator_user(org, f'teacher-{i}', f'{name}@example.test', name)
             for i, (name, org) in enumerate([('Assistant owner', ORG_A), ('Activity owner', ORG_A),
                 ('Instructor', ORG_A), ('Unrelated', ORG_A), ('Foreign', ORG_B)])]
    with db.get_connection() as c:
        c.execute('''CREATE TABLE T_lti_activities (id INTEGER PRIMARY KEY, resource_link_id TEXT UNIQUE,
            organization_id INTEGER, owner_email TEXT, owner_name TEXT, activity_name TEXT, activity_type TEXT,
            context_id TEXT, context_title TEXT, status TEXT, setup_config TEXT, chat_visibility_enabled INTEGER,
            created_at INTEGER)''')
        for aid, kind in [(1, 'chat'), (2, 'file_evaluation'), (3, 'llm_access')]:
            c.execute('INSERT INTO T_lti_activities VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (aid, f'resource-{aid}', ORG_A, 'Activity owner@example.test', 'Activity owner', f'Activity {aid}',
                 kind, 'course-1', 'Databases', 'active', '{}', 0, 1))
        from lamb.modules.file_evaluation.migrations import MIGRATION_SQL
        for sql in MIGRATION_SQL:
            c.execute(sql.format(table_prefix='T_'))
        c.execute('CREATE TABLE T_assistants (id INTEGER PRIMARY KEY, name TEXT, description TEXT, owner TEXT, organization_id INTEGER, api_callback TEXT)')
        c.execute('CREATE TABLE T_assistant_publish (assistant_id INTEGER, oauth_consumer_name TEXT, group_id TEXT, group_name TEXT)')
        c.execute('CREATE TABLE T_assistant_shares (assistant_id INTEGER, shared_with_user_id INTEGER)')
        c.execute('CREATE TABLE T_lti_activity_assistants (activity_id INTEGER, assistant_id INTEGER, added_at INTEGER)')
        for aid, org in [(11, ORG_A), (12, ORG_B)]:
            c.execute('INSERT INTO T_assistants VALUES (?,?,?,?,?,?)', (aid, 'Shared evaluator', '', 'Assistant owner@example.test', org,
                json.dumps({'rag_processor': 'rubric_rag', 'rubric_id': 'rubric-1'})))
            c.execute('INSERT INTO T_assistant_publish VALUES (?,?,?,?)', (aid, f'published-{aid}', 'g', 'Group'))
            c.execute('INSERT INTO T_assistant_shares VALUES (?,?)', (aid, users[1]))
        access.migrate(c.cursor(), 'T_')
        access.migrate(c.cursor(), 'T_')
        from lamb import lms_schema, lms_identity
        lms_schema.migrate(c.cursor(), 'T_')
        lms_schema.instructor_status(c.cursor(), 'T_')
        lms_identity.assign(c, 'T_', ORG_A, INSTANCE)
        lms_identity.assign(c, 'T_', ORG_B, INSTANCE)
    for name in ('get_published_assistants_for_org_user', 'get_lti_activities_by_org', 'get_activity_assistants'):
        setattr(db, name, MethodType(getattr(LambDatabaseManager, name), db))
    db.assistant_has_rubric_for_eval = LambDatabaseManager.assistant_has_rubric_for_eval
    db.get_lti_activity_by_resource_link = lambda rid: db._one('SELECT * FROM T_lti_activities WHERE resource_link_id=?', (rid,))
    manager = SimpleNamespace(db_manager=db)
    manager.identify_instructor = lambda **kw: LtiActivityManager.identify_instructor(manager, **kw)
    manager.get_published_assistants_for_instructor = lambda creators: {c['organization_id']: db.get_published_assistants_for_org_user(c['organization_id'], c['id'], c['user_email']) for c in creators}
    monkeypatch.setattr(catalogue, 'db', db)
    monkeypatch.setattr(lti_router, 'db_manager', db)
    monkeypatch.setattr(lti_router, 'manager', manager)
    monkeypatch.setattr(fe._service, 'db', db)
    monkeypatch.setattr(fe._service, 'get_submissions_by_activity', lambda aid: [])
    monkeypatch.setattr(fe._service, 'get_dashboard_stats', lambda aid: {})
    current = {'id': users[1]}
    app = FastAPI()
    app.include_router(catalogue.router, prefix='/activities')
    app.include_router(lti_router.router, prefix='/lti')
    app.include_router(fe.router, prefix='/fe')
    from lamb.token_dealer.lti import router as td_router
    app.include_router(td_router, prefix='/td')
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        user=db.get_creator_user_by_id(current['id']), token_payload={},
        organization=db.get_organization_by_id(db.get_creator_user_by_id(current['id'])['organization_id']))
    return SimpleNamespace(db=db, users=users, current=current, client=TestClient(app))


def assessment_token(env, url):
    page = urlparse(url)
    query = parse_qs(page.query)
    assert 'token' not in query
    data = {'view': query['view'][0], 'ticket': parse_qs(page.fragment)['launch'][0]}
    reply = env.client.post('/fe/activities/2/session', data=data)
    assert reply.status_code == 200 and reply.headers['cache-control'] == 'no-store'
    return reply.json()['token']


def chat_launch(env, user):
    return lti_router._create_dashboard_jwt(access.activity_by_id(env.db, 1),
        {"email": f"teacher-{user}@school.example", "display_name": "Teacher"},
        f"teacher-{user}", lms_instance=INSTANCE)


def grant(env, activity=1, user=2):
    access.record_launch(env.db, access.activity_by_id(env.db, activity),
        {'lti_lms_user_id': f'teacher-{user}', 'lti_lms_instance': INSTANCE})


def test_the_identity_of_a_launch_is_only_read(env):
    from lamb import lms_identity
    grant(env)

    def stored():
        with env.db.get_connection() as c:
            return dict(c.execute(f'SELECT lms_user_id, id FROM {env.db.table_prefix}lms_identities'))

    before = stored()
    assert lms_identity.known(env.db, INSTANCE, 'teacher-2') == before['teacher-2']
    for instance, subject in ((INSTANCE, 'teacher-9'), ('other.example', 'teacher-2'), (INSTANCE, ''), ('', 'teacher-2')):
        assert lms_identity.known(env.db, instance, subject) is None
    assert stored() == before


def test_shared_assistant_user_owns_activity_but_assistant_owner_does_not(env):
    activity = access.activity_by_id(env.db, 1)
    creator = env.db.get_creator_user_by_id(env.users[1])
    assert access.validate_assistants(env.db, activity, creator, [11]) == [11]
    assert access.relationship(env.db, activity, creator) == 'owner'
    assert access.relationship(env.db, activity, env.db.get_creator_user_by_id(env.users[0])) == 'catalogue'
    grant(env, user=1)
    token = chat_launch(env, 1)
    info = env.client.get('/lti/dashboard/info', params={'resource_link_id': 'resource-1', 'token': token})
    assert info.status_code == 200 and info.json()['is_owner'] is True
    env.current['id'] = env.users[0]
    assert env.client.post('/activities/1/open').status_code == 404


def test_catalogue_is_org_scoped_and_contains_no_setup_or_student_data(env):
    env.current['id'] = env.users[3]
    rows = env.client.get('/activities').json()['activities']
    assert len(rows) == 3
    assert all(not r['can_manage'] and r['relationship'] == 'catalogue' for r in rows)
    assert not {'setup_config', 'submissions', 'resource_link_id', 'token'} & rows[0].keys()
    assert env.client.post('/activities/1/open').status_code == 404
    env.current['id'] = env.users[4]
    assert env.client.get('/activities').json()['activities'] == []
    assert env.client.post('/activities/1/open').status_code == 404


def test_verified_instructor_can_manage_without_access_to_private_assistants(env):
    grant(env)
    token = chat_launch(env, 2)
    info = env.client.get('/lti/dashboard/info', params={'token': token, 'resource_link_id': 'resource-1'})
    assert info.status_code == 200 and info.json()['is_owner'] is False
    assert info.json()['lms_origin'] == 'moodle.school.example'
    assert info.json()['can_manage'] is True
    assert env.client.get('/lti/setup/info', params={'token': token}).status_code == 200
    assert env.client.post('/lti/reconfigure', data={'token': token, 'assistant_ids': 11}).status_code == 403
    # Reading the conversations is no longer refused for a switch: the teachers of a chat activity
    # always read them (see tests/test_teacher_access.py).
    assert env.client.get('/lti/dashboard/chats', params={'token': token, 'resource_link_id': 'resource-1'}).status_code != 403


def test_changed_role_revokes_only_that_activity(env):
    grant(env)
    grant(env, activity=2)
    token = chat_launch(env, 2)
    claims = {'lti_lms_user_id': 'teacher-2', 'lti_lms_instance': INSTANCE}
    access.record_launch(env.db, access.activity_by_id(env.db, 1), claims, instructor=False)
    assert env.client.get('/lti/dashboard/info', params={'token': token, 'resource_link_id': 'resource-1'}).status_code == 403
    assert access.current_instructor(env.db, access.activity_by_id(env.db, 2), 'teacher-2', INSTANCE)
    grant(env)
    token = chat_launch(env, 2)
    assert env.client.get('/lti/dashboard/info', params={'token': token, 'resource_link_id': 'resource-1'}).status_code == 200


def test_file_evaluation_activity_teachers_can_edit(env, grading_launch):
    grant(env, activity=2)
    token = grading_launch()
    view = env.client.get('/fe/activities/2/view', headers={'Authorization': 'Bearer ' + token})
    assert view.status_code == 200, view.text
    assert view.json()['activity_info']['is_owner'] is False
    assert env.client.put('/fe/activities/2/setup-config', headers={'Authorization': 'Bearer ' + token}, json={'description': 'changed'}).status_code == 200
    assert view.json()['activity_info']['can_manage'] is True
    grant(env, activity=2, user=1)
    owner = grading_launch('teacher-1')
    response = env.client.put('/fe/activities/2/setup-config', headers={'Authorization': 'Bearer ' + owner}, json={'evaluator_id': '11', 'description': 'changed'})
    assert response.status_code == 200, response.text
    cfg = json.loads(access.activity_by_id(env.db, 2)['setup_config'])
    assert cfg == {'evaluator_id': '11', 'description': 'changed'}
    assert env.client.put('/fe/activities/2/setup-config', headers={'Authorization': 'Bearer ' + owner}, json={'evaluator_id': 12}).status_code == 403
    assert env.client.get('/fe/activities/1/view', headers={'Authorization': 'Bearer ' + token}).status_code == 403


@pytest.mark.parametrize("user", [0, 1, 2, 3, 4])
def test_creator_catalogue_never_issues_course_sessions(env, user):
    for aid in (1, 2, 3):
        grant(env, activity=aid)
        env.current["id"] = env.users[user]
        assert env.client.post(f"/activities/{aid}/open").status_code == 404
    assert all(not row["can_manage"] for row in env.client.get("/activities").json()["activities"])


def test_old_creator_dashboard_sessions_do_not_survive_the_upgrade(env):
    from lamb import auth
    grant(env)
    for user in (1, 2):
        claims = auth.decode_token(chat_launch(env, user))
        token = auth.create_token(dict(claims, activity_creator_id=env.users[user]))
        for view in ("info", "stats", "students", "chats", "chats/export"):
            reply = env.client.get("/lti/dashboard/" + view,
                                   params={"token": token, "resource_link_id": "resource-1"})
            assert reply.status_code == 403


def test_legacy_context_is_unknown_until_verified_and_cannot_be_rebound(env):
    activity = access.activity_by_id(env.db, 1)
    assert access.context(env.db, activity)['context_known'] is False
    grant(env)
    with pytest.raises(Exception) as exc:
        access.record_launch(env.db, access.activity_by_id(env.db, 1), {'lti_lms_instance': 'other.example'}, instructor=False)
    assert exc.value.status_code == 403
    assert access.activity_by_id(env.db, 1)['lms_origin'] == 'moodle.school.example'


def test_removing_assistant_share_blocks_replacement_but_does_not_transfer_activity(env):
    with env.db.get_connection() as c:
        c.execute('DELETE FROM T_assistant_shares')
    activity = access.activity_by_id(env.db, 1)
    creator = env.db.get_creator_user_by_id(env.users[1])
    assert access.is_owner(activity, creator)
    with pytest.raises(Exception) as exc:
        access.validate_assistants(env.db, activity, creator, [11])
    assert exc.value.status_code == 403


def test_course_only_readers_see_just_their_activity_chats(env, monkeypatch):
    import sqlite3
    from lamb.services.chat_analytics_service import ChatAnalyticsService
    with env.db.get_connection() as c:
        from tests.native_chat_analytics_fixture import create_reports
        create_reports(c,"T_")
        c.execute("UPDATE T_lti_activities SET chat_visibility_enabled=1 WHERE id=1")
        c.execute("INSERT INTO T_activity_chat_reports VALUES (?,?,?,?,?,?,?,?,?)",("private",7,"Private",1,1,
                  json.dumps({"history":{"messages":{"q":{"role":"user","content":"private work"}}}}),11,1,None))
    service = ChatAnalyticsService.__new__(ChatAnalyticsService)
    service.lamb_db = env.db
    # This fixture represents three course roles, none with a Creator share.
    monkeypatch.setattr("lamb.teacher_access.level", lambda *_: "activity")

    def scoped(index):
        return service.for_auth(AuthContext(user=env.db.get_creator_user_by_id(env.users[index]),
            token_payload={}, organization={'id': ORG_A}))
    assert scoped(0).get_chats_for_assistant(11)['total'] == 0
    assert scoped(0).get_chat_detail('private', 11) is None
    assert scoped(0).get_assistant_stats(11)['stats']['total_chats'] == 0
    assert scoped(1).get_chat_detail('private', 11) is not None
    grant(env)
    assert scoped(2).get_chat_detail('private', 11) is not None
    # The old per-activity switch no longer hides an activity's conversations from its teachers.
    with env.db.get_connection() as c:
        c.execute('UPDATE T_lti_activities SET chat_visibility_enabled=0 WHERE id=1')
    assert scoped(1).get_chat_detail('private', 11) is not None


def test_an_lti13_launch_records_the_installation_as_the_lms_names_itself(env):
    from lamb.lti13.store import Store
    store = Store(env.db)
    registration = dict(name='Platform', issuer='https://platform.example', client_id='client-1',
        authorization_url='https://platform.example/authorize', token_url='https://platform.example/token',
        jwks_url='https://platform.example/jwks', deployment_ids=['deployment-1', 'deployment-2'],
        organization_ids=[ORG_A], service_origins=['https://platform.example'], enabled=True)
    registration['organization_ids'] = [ORG_A]
    reg = store.save_registration(registration)
    rid = store.object_id(reg, registration['deployment_ids'][0], 'resource', 'same-link')
    with env.db.get_connection() as c:
        c.execute('UPDATE T_lti_activities SET resource_link_id=? WHERE id=1', (rid,))
    with env.db.get_connection() as c:
        c.execute("UPDATE T_lti_activities SET lms_origin='', lms_scope='' WHERE id=1")
        # An organization that has not met its LMS yet: the first teacher's launch names it.
        for table in ('lms_instructors', 'lms_students', 'lms_activities', 'lti_creators'):
            c.execute(f'DELETE FROM T_{table}')
        c.execute('UPDATE T_organizations SET lms_origin_id=NULL WHERE id=?', (ORG_A,))
    handle = store.instance_handle(reg, 'deployment-1', store.installation_for(store.registration(reg), 'moodle.new.example'))
    activity = access.activity_by_id(env.db, 1)
    access.record_launch(env.db, activity, {'lti_lms_instance': handle, 'lti_lms_user_id': '9'}, instructor=True)
    assert activity['lms_origin'] == 'moodle.new.example'
    assert json.loads(activity['lms_scope']) == ['1.3', 'moodle.new.example']
    # The same installation on LTI 1.1 is the same installation; that it was seen there stays on record.
    access.record_launch(env.db, activity, {'lti_lms_instance': 'moodle.new.example', 'lti_lms_user_id': '42'}, instructor=False)
    assert json.loads(activity['lms_scope']) == ['1.1', 'moodle.new.example']
    access.record_launch(env.db, activity, {'lti_lms_instance': handle, 'lti_lms_user_id': '42'}, instructor=False)
    assert json.loads(access.activity_by_id(env.db, 1)['lms_scope']) == ['1.1', 'moodle.new.example']
    # Another installation is refused on either version.
    other = store.save_registration({**registration, 'issuer': 'https://other.example', 'client_id': 'client-2'})
    stranger = store.instance_handle(other, 'deployment-1', store.installation_for(store.registration(other), 'moodle.other.example'))
    for instance in (stranger, 'moodle.other.example'):
        with pytest.raises(HTTPException) as refused:
            access.record_launch(env.db, activity, {'lti_lms_instance': instance, 'lti_lms_user_id': '42'}, instructor=False)
        assert refused.value.status_code == 403
    # A record of a build before #579 (registration and deployment) is read as that registration's installation.
    assert access.scope_instance(env.db, json.dumps(['1.3', reg, 'deployment-1'])) == 'moodle.new.example'
    assert access.same_scope(json.dumps(['1.3', reg, 'deployment-1']), json.dumps(['1.1', 'moodle.new.example']), env.db)


def test_llm_access_instructors_share_timetable_control_without_taking_ownership(env, monkeypatch, tmp_path):
    from lamb.migrations import MigrationRunner
    from lamb.token_dealer import wiring
    from lamb.token_dealer.service import TokenDealerService
    from lamb.token_dealer.store import TokenDealerStore
    from lamb.token_dealer.settings import Settings
    from lamb.token_dealer.ledger import UsageLedger
    from tests.test_token_dealer import FakeProxy
    with env.db.get_connection() as c:
        MigrationRunner(env.db)._migration_33(c.cursor())
    settings = Settings(enabled=True, proxy_url='http://synthetic', proxy_admin_key='test', models=['course-model'])
    store = TokenDealerStore(env.db)
    service = TokenDealerService(store, lambda org: settings, lambda org: FakeProxy())
    monkeypatch.setattr(wiring, 'store', lambda: store)
    monkeypatch.setattr(wiring, 'service', lambda: service)
    monkeypatch.setattr(wiring, 'settings_for', lambda org: settings)
    monkeypatch.setattr(wiring, 'ledger', lambda: UsageLedger(tmp_path / 'usage.db'))
    service.configure_activity(ORG_A, 'resource-3', 'Activity owner@example.test', ['course-model'], {'mode': 'always', 'timezone': 'UTC'}, slot_tokens=1000)
    grant(env, activity=3)
    from lamb.token_dealer import lti
    td = store.get_activity_by_resource_link("resource-3")

    def launch(user):
        page = lti.launch_redirect("", td, True, f"teacher-{user}", "", "Teacher", INSTANCE)
        url = urlparse(page.headers["location"])
        assert url.path.endswith('/llm_access/manage') and not url.query
        data = {'kind': 'manage', 'ticket': parse_qs(url.fragment)['launch'][0]}
        reply = env.client.post('/td/start', data=data)
        assert reply.status_code == 200 and 'no-store' in reply.headers['cache-control']
        assert env.client.post('/td/start', data=data).status_code == 403
        return reply.json()['token']

    old = lti.make_token({"type": "manage", "activity_id": td["id"], "activity_creator_id": env.users[1],
                          "lti_activity_id": 3, "lti_resource_link_id": "resource-3"})
    assert lti.read_token(old, "manage") is None
    instructor = launch(2)
    page = env.client.post('/td/manage', data={'token': instructor})
    assert page.status_code == 200, page.text
    assert 'Change limits and timetable' in page.text
    assert 'moodle.school.example' in page.text and 'Databases' in page.text
    reply = env.client.post('/td/configure', data={'token': instructor, 'models': 'course-model',
                            'slot_tokens': '2000'}, follow_redirects=False)
    assert reply.status_code == 303
    assert env.client.post('/td/override', data={'token': instructor, 'override': 'closed'},
                           follow_redirects=False).status_code == 303
    changed = store.get_activity(td['id'])
    assert changed['slot_tokens'] == 2000 and changed['override'] == 'closed'
    assert changed['owner_email'] == td['owner_email']
    grant(env, activity=3, user=1)
    owner = launch(1)
    assert 'Change limits and timetable' in env.client.post('/td/manage', data={'token': owner}).text
    assert env.client.post('/td/override', data={'token': owner, 'override': 'closed'}, follow_redirects=False).status_code == 303


@pytest.fixture
def grading_launch(env, monkeypatch):
    import time
    from lamb.modules.base import LTIContext
    from lamb.modules.file_evaluation import module

    monkeypatch.setattr(module, 'db_manager', env.db)
    monkeypatch.setattr('lamb.lti_activity_manager.LambDatabaseManager', lambda: env.db)
    manager = lti_router.manager
    manager.get_public_base_url = lambda request: 'http://testserver'
    manager.link_identity = lambda **kwargs: LtiActivityManager.link_identity(manager, **kwargs)

    def launch(user='teacher-2', age=25):
        ctx = LTIContext(resource_link_id='resource-2', lms_user_id=user, lms_email=f'{user}@school.example',
                         username=user, display_name='Teacher', roles='Instructor', is_instructor=True,
                         context_id='course-1', context_title='Databases', lms_instance=INSTANCE,
                         launched_at=int(time.time()) - age)
        access.record_launch(env.db, access.activity_by_id(env.db, 2),
                            {'lti_lms_user_id': user, 'lti_lms_instance': INSTANCE})
        page = module.on_instructor_launch(ctx)
        return assessment_token(env, page.headers['location'])

    return launch


def test_grading_offers_only_the_instructors_own_accounts_and_keeps_return_clock(env, grading_launch):
    from lamb import auth, lti_onboarding
    grant(env, activity=2)
    token = grading_launch()
    params = {'token': token}
    view = env.client.get('/fe/activities/2/view', headers={'Authorization': 'Bearer ' + token})
    assert view.status_code == 200
    info = view.json()['activity_info']
    assert info['is_owner'] is False
    assert [a['creator_user_id'] for a in info['creator_access']] == [env.users[2]]
    for account in (None, '', env.users[1], env.users[4]):
        form = dict(params, creator_user_id=account) if account is not None else params
        assert env.client.post('/lti/grading/creator', data=form, follow_redirects=False).status_code == 403
    form = dict(params, creator_user_id=env.users[2])
    enter = env.client.post('/lti/grading/creator', data=form, follow_redirects=False)
    assert enter.status_code == 303
    dest = urlparse(enter.headers['location'])
    assert dest.path == '/assistants'
    query = parse_qs(dest.query)
    assert auth.decode_token(query['token'][0])['sub'] == str(env.users[2])
    back = lti_onboarding.read_return(query['activity'][0])
    assert back['lti_resource_link_id'] == 'resource-2'
    assert back['lti_launched_at'] == auth.decode_token(token)['lti_launched_at']
    assert env.client.put('/fe/activities/2/setup-config', headers={'Authorization': 'Bearer ' + token}, json={'description': 'x'}).status_code == 200
    access.record_launch(env.db, access.activity_by_id(env.db, 2),
                         {'lti_lms_user_id': 'teacher-2', 'lti_lms_instance': INSTANCE}, instructor=False)
    assert env.client.put('/fe/activities/2/setup-config', headers={'Authorization': 'Bearer ' + token}, json={'description': 'y'}).status_code == 403
    assert env.client.post('/lti/grading/creator', data=form, follow_redirects=False).status_code == 403
    grant(env, activity=2)
    token = grading_launch()
    form['token'] = token
    with env.db.get_connection() as c:
        c.execute('UPDATE T_Creator_users SET enabled=0 WHERE id=?', (env.users[2],))
    assert env.client.post('/lti/grading/creator', data=form, follow_redirects=False).status_code == 403


def test_first_grading_launch_can_redeem_a_creator_code_without_taking_ownership(env, grading_launch):
    from lamb import auth, lti_onboarding
    from tests.test_lti_onboarding import ticket_in
    # An unlinked legacy owner cannot issue personal Creator accounts to colleagues.
    with env.db.get_connection() as c:
        c.execute("UPDATE T_lti_activities SET owner_email='legacy@example.test' WHERE id=2")
    token = grading_launch('new-teacher')
    info = env.client.get('/fe/activities/2/view', headers={'Authorization': 'Bearer ' + token}).json()['activity_info']
    assert info['creator_access'] == []
    page = env.client.post('/lti/grading/creator', data={'token': token})
    assert page.status_code == 200 and 'Creator code' in page.text
    ticket = ticket_in(page)
    assert lti_onboarding.read_ticket(ticket)['lti_lms_user_id'] == 'new-teacher'
    code = lti_onboarding.create_code(env.db, ORG_B)['code']
    enter = env.client.post('/lti/onboarding', data={'code': code, 'ticket': ticket}, follow_redirects=False)
    assert enter.status_code == 303
    url = urlparse(enter.headers['location'])
    assert url.path == '/assistants'
    query = parse_qs(url.query)
    user = env.db.get_creator_user_by_id(int(auth.decode_token(query['token'][0])['sub']))
    assert user['organization_id'] == ORG_B
    back = lti_onboarding.read_return(query['activity'][0])
    assert back['lti_resource_link_id'] == 'resource-2'
    assert back['lti_launched_at'] == auth.decode_token(token)['lti_launched_at']
    assert access.activity_by_id(env.db, 2)['owner_email'] == 'legacy@example.test'


def test_grading_entry_requires_the_original_active_instructor_launch(env, grading_launch):
    from lamb import auth, lti_onboarding
    expired = grading_launch(age=lti_onboarding.ACTIVITY_SESSION_SECONDS + 1)
    view = env.client.get('/fe/activities/2/view', headers={'Authorization': 'Bearer ' + expired})
    assert view.status_code == 200 and 'creator_access' not in view.json()['activity_info']
    assert env.client.post('/lti/grading/creator', data={'token': expired}).status_code == 403
    claims = auth.decode_token(grading_launch())
    old = auth.create_token(dict(claims, activity_creator_id=env.users[1]))
    assert env.client.get('/fe/activities/2/view', headers={'Authorization': 'Bearer ' + old}).status_code == 403
    assert env.client.post('/lti/grading/creator', data={'token': old}).status_code == 403
    for delta in ({'is_instructor': False}, {'lti_launched_at': None}, {'lti_activity_id': 1},
                  {'lti_resource_link_id': 'resource-1'}, {'lti_type': 'setup'}, {'lti_lms_user_id': ''}):
        invalid = auth.create_token(dict(claims, **delta))
        assert env.client.post('/lti/grading/creator', data={'token': invalid}).status_code == 403
    dashboard = auth.create_token(dict(claims, lti_type='dashboard'))
    form = {'token': dashboard, 'creator_user_id': env.users[2]}
    assert env.client.post('/lti/grading/creator', data=form, follow_redirects=False).status_code == 303
    with env.db.get_connection() as c:
        c.execute("UPDATE T_lti_activities SET status='inactive' WHERE id=2")
    assert env.client.post('/lti/grading/creator', data=form, follow_redirects=False).status_code == 403
