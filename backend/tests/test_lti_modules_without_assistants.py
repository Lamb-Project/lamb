"""lamb-0.8 changes to the 1.0-alpha LTI router: modules that need no assistants (LLM access)."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from lamb import lti_router
from lamb.modules import discover_modules, get_module
from lamb.token_dealer import wiring
from lamb.token_dealer.service import TokenDealerService
from lamb.token_dealer.settings import Settings

CU = {'id': 5, 'organization_id': 3, 'user_email': 't@x.edu', 'user_name': 'Teacher'}
JWT = {'lti_type': 'setup', 'lti_resource_link_id': 'rl-1', 'lti_creator_user_ids': [5], 'lti_lms_user_id': 'teacher-1',
       'lti_lms_email': 't@x.edu', 'lti_context_id': 'c1', 'lti_context_title': 'Databases'}


@pytest.fixture
def env(monkeypatch):
    discover_modules()
    calls, created = [], {}
    monkeypatch.setattr(wiring, 'settings_for', lambda org: Settings(enabled=True, proxy_url='http://p', models=['m']))
    # The setup page asks the service whether this teacher could hand out keys; no allowance limit here.
    monkeypatch.setattr(wiring, 'service', lambda: TokenDealerService(SimpleNamespace(teacher_accounts=lambda org: ({}, {}, {})), lambda org: wiring.settings_for(org), lambda org: None))
    monkeypatch.setattr(lti_router, '_validate_lti_jwt', lambda token, kind: JWT if kind == 'setup' else None)
    db = SimpleNamespace(
        get_creator_user_by_id=lambda i: CU, get_organization_by_id=lambda i: {'name': 'UPC'},
        get_organization_by_slug=lambda slug: {},
        get_published_assistants_for_org_user=lambda *a: [], get_lti_activity_by_resource_link=lambda rl: created.get(rl),
        delete_lti_activity=lambda i: calls.append(('delete', i)), get_assistant_by_id=lambda i: None)
    monkeypatch.setattr(lti_router, 'db_manager', db)
    monkeypatch.setattr(lti_router.activity_access, 'record_launch', lambda *a, **kw: None)
    # The instructor is identified from the LMS user of the token, never from a list in it.
    monkeypatch.setattr(lti_router.manager, 'identify_instructor', lambda **kw: [CU] if kw.get('lms_user_id') == 'teacher-1' else [])
    monkeypatch.setattr(lti_router.manager, 'get_published_assistants_for_instructor', lambda cus: {})
    monkeypatch.setattr(lti_router.manager, 'configure_activity',
                        lambda **kw: calls.append(('create', kw['activity_type'], kw['assistant_ids'])) or
                        created.setdefault('rl-1', {'id': 9, 'resource_link_id': 'rl-1', 'activity_type': kw['activity_type'],
                                                    'organization_id': 3}))
    monkeypatch.setattr(lti_router.manager, 'get_public_base_url', lambda req: 'https://lamb.x')
    app = FastAPI()
    app.include_router(lti_router.router, prefix='/lamb/v1/lti')
    return SimpleNamespace(client=TestClient(app), calls=calls)


def test_setup_info_offers_llm_access_to_an_org_without_assistants(env):
    info = env.client.get('/lamb/v1/lti/setup/info', params={'token': 't'}).json()
    assert info['orgs_with_assistants'] == {'3': []}
    # Nothing published: LLM access is the one kind this teacher can create there (15 November 2026).
    assert info['org_modules'] == {'3': ['llm_access']}
    assert [(m['name'], m['requires_assistants']) for m in info['modules']] == [('llm_access', False)]


def test_chat_still_needs_an_assistant(env):
    r = env.client.post('/lamb/v1/lti/configure', json={'token': 't', 'organization_id': 3, 'activity_type': 'chat'})
    assert r.status_code == 400 and 'assistant' in r.json()['detail'] and env.calls == []


def test_llm_access_is_configured_without_assistants_and_redirects_to_its_page(env, monkeypatch):
    mod = get_module('llm_access')
    monkeypatch.setattr(mod, 'on_activity_configured', lambda aid, data: env.calls.append(('module', aid, data['pool_tokens'])))
    monkeypatch.setattr(mod, 'configured_redirect', lambda base, a, u, e, **kw: f'{base}/lamb/v1/modules/llm_access/manage#launch=x')
    r = env.client.post('/lamb/v1/lti/configure', json={'token': 't', 'organization_id': 3, 'activity_type': 'llm_access',
                                                         'pool_tokens': '5000'})
    assert r.status_code == 200 and r.json()['redirect_url'].endswith('/llm_access/manage#launch=x')
    assert r.headers['cache-control'] == 'no-store'
    assert env.calls == [('create', 'llm_access', []), ('module', 9, '5000')]


def test_a_failed_module_setup_removes_the_new_activity(env, monkeypatch):
    mod = get_module('llm_access')
    def refuse(aid, data):
        raise HTTPException(status_code=400, detail='this organization requires a pool')
    monkeypatch.setattr(mod, 'on_activity_configured', refuse)
    r = env.client.post('/lamb/v1/lti/configure', json={'token': 't', 'organization_id': 3, 'activity_type': 'llm_access'})
    assert r.status_code == 400 and r.json()['detail'] == 'this organization requires a pool'
    assert env.calls[-1] == ('delete', 9)


def test_an_unavailable_module_is_refused(env, monkeypatch):
    monkeypatch.setattr(wiring, 'settings_for', lambda org: Settings(enabled=False))
    r = env.client.post('/lamb/v1/lti/configure', json={'token': 't', 'organization_id': 3, 'activity_type': 'llm_access'})
    assert r.status_code == 400 and 'not available' in r.json()['detail']


def test_module_redirects_use_the_deployment_public_host(monkeypatch):
    import config
    from lamb.modules.base import module_public_base
    monkeypatch.delenv('LAMB_PUBLIC_BASE_URL', raising=False)
    monkeypatch.setattr(config, 'LAMB_WEB_HOST', 'https://lamb.example.edu/')
    assert module_public_base() == 'https://lamb.example.edu'
    monkeypatch.setenv('LAMB_PUBLIC_BASE_URL', 'https://public.example.edu')
    assert module_public_base() == 'https://public.example.edu'


def test_same_named_organizations_are_told_apart_by_slug(env, monkeypatch):
    users = {5: {**CU, 'organization_id': 3}, 6: {**CU, 'id': 6, 'organization_id': 4}}
    orgs = {3: {'name': 'UPC', 'slug': 'upc-a'}, 4: {'name': 'UPC', 'slug': 'upc-b'}}
    monkeypatch.setattr(lti_router.manager, 'identify_instructor', lambda **kw: list(users.values()))
    monkeypatch.setattr(lti_router.db_manager, 'get_organization_by_id', orgs.get, raising=False)
    info = env.client.get('/lamb/v1/lti/setup/info', params={'token': 't'}).json()
    assert info['needs_org_selection'] and info['org_names'] == {'3': 'UPC (upc-a)', '4': 'UPC (upc-b)'}


def test_setup_extras_cannot_override_verified_identity_or_resource(env, monkeypatch):
    mod = get_module('llm_access')
    received = {}
    monkeypatch.setattr(mod, 'on_activity_configured', lambda aid, data: received.update(data))
    monkeypatch.setattr(mod, 'configured_redirect', lambda *args, **kw: '/llm-access')
    r = env.client.post('/lamb/v1/lti/configure', json={
        'token':'t', 'organization_id':3, 'activity_type':'llm_access',
        'resource_link_id':'another-registration-resource', 'configured_by_email':'other@example.edu',
        'lms_email':'other@example.edu', 'activity_name':'untrusted-name', 'pool_tokens':'5000'})
    assert r.status_code == 200
    assert received['resource_link_id'] == JWT['lti_resource_link_id']
    assert received['configured_by_email'] == CU['user_email']
    assert received['lms_email'] == JWT['lti_lms_email']
    assert received['activity_name'] == JWT['lti_context_title']
    assert received['pool_tokens'] == '5000'
