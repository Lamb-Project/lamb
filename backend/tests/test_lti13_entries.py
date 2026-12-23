"""The organization's Creator link and one published assistant on LTI 1.3 (#590), through the unified
launch with custom parameters: the same accounts and conversations as on LTI 1.1."""
from types import SimpleNamespace

import pytest
from fastapi.responses import JSONResponse

from lamb import auth as lamb_auth, lms_review, lti13_entries, lti_access, lti_creator_router, lti_users_router
from tests.test_lti_one_installation import lms  # noqa: F401  (the fixture)
from tests.test_lti_onboarding import ORG_A, ORG_B


@pytest.fixture
def entries(lms, monkeypatch):
    monkeypatch.setattr(lti13_entries, 'db_manager', lms.db)
    monkeypatch.setattr(lti_creator_router, 'db_manager', lms.db)
    lms.db.get_published_assistant_by_oauth_consumer = lambda key: {'assistant_id': 5} if key in ('pub-alpha', 'pub-beta') else None
    monkeypatch.setattr(lti_users_router, '_published_organization',
                        lambda key: lms.db.get_organization_by_id({'pub-alpha': ORG_A, 'pub-beta': ORG_B}[key]))
    opened = []

    async def open_published_assistant(username, key, *, subject, installation, resource, session_instance, embedded, locale):
        assert embedded is False and locale == ''
        opened.append((username, key, subject, installation, resource, session_instance))
        return JSONResponse({'opened': key})
    monkeypatch.setattr(lti_users_router, 'open_published_assistant', open_published_assistant)
    return SimpleNamespace(lms=lms, opened=opened)


def token_of(response):
    return lamb_auth.decode_token(response.headers['location'].split('token=')[1])


def test_a_teacher_opens_lamb_creator_in_the_organization_and_keeps_the_lti11_account(entries):
    lms = entries.lms
    # The account the organization's LTI 1.1 Creator tool made for LMS user 42.
    earlier = lms.db.create_lti_creator_user(ORG_A, '42', 'lti_creator_alpha_42@lamb-lti.local', 'Ana')
    lti_access.save_settings(lms.db, ORG_A, {'locked_instances': ['moodle.school.example']})
    response = lms.on13('creator-link', teacher=True, custom={'lamb_tool': 'creator', 'organization': 'alpha'})
    assert response.status_code == 303 and '/assistants?token=' in response.headers['location']
    claims = token_of(response)
    assert claims['sub'] == str(earlier) and claims['lti_identity']['lms_user_id'] == '42'
    assert claims['lti13_registration_id'] == lms.school['id']      # the session belongs to the registration
    assert lms.db.count('Creator_users') == 1
    # The link opens an account and gives none: that takes a code or a colleague's activity, as on LTI 1.1.
    fresh = lms.on13('creator-link', user='43', login='ben', teacher=True, custom={'lamb_tool': 'creator', 'organization': 'alpha'})
    assert fresh.status_code == 403 and "organization's code" in fresh.text and lms.db.count('Creator_users') == 1


@pytest.mark.parametrize('custom,status,words', [
    ({'lamb_tool': 'creator', 'organization': 'beta'}, 404, 'which this LAMB does not have or which this LMS may not use'),
    ({'lamb_tool': 'creator', 'organization': 'lamb'}, 404, 'which this LAMB does not have or which this LMS may not use'),
    ({'lamb_tool': 'creator'}, 404, 'organization'),
    ({'lamb_tool': 'paint'}, 400, 'which does not exist'),
])
def test_an_organization_the_registration_does_not_list_or_an_unknown_tool_gets_a_page(entries, custom, status, words):
    response = entries.lms.on13('creator-link', teacher=True, custom=custom)
    assert response.status_code == status and words in response.text and entries.lms.db.count('Creator_users') == 0


def test_a_student_cannot_open_lamb_creator(entries):
    response = entries.lms.on13('creator-link', teacher=False, custom={'lamb_tool': 'creator', 'organization': 'alpha'})
    assert response.status_code == 403 and 'for teachers only' in response.text and entries.lms.db.count('Creator_users') == 0


def test_a_student_opens_one_published_assistant_as_on_lti11(entries):
    response = entries.lms.on13('assistant-link', login='ana', custom={'lamb_tool': 'assistant', 'assistant': 'pub-alpha'})
    assert response.json() == {'opened': 'pub-alpha'}
    username, key, subject, installation, resource, handle = entries.opened[0]
    assert (username, key, subject, installation, resource) == ('ana', 'pub-alpha', '42', 'moodle.school.example', 'assistant-link')
    assert entries.lms.store.instance(handle)[0] == installation
    # Without a login name the LMS user id is the name, as on LTI 1.1.
    entries.lms.on13('assistant-link', user='77', login='', custom={'lamb_tool': 'assistant', 'assistant': 'pub-alpha'})
    assert entries.opened[-1][:3] == ('77', 'pub-alpha', '77')


@pytest.mark.parametrize('custom', [
    {'lamb_tool': 'creator', 'organization': 'alpha'}, {'lamb_tool': 'assistant', 'assistant': 'pub-alpha'}, None])
def test_an_organization_waiting_after_an_upgrade_says_so_and_the_launch_suggests_its_lms(entries, custom):
    lms = entries.lms
    lms.activity('57')  # from before installations were recorded
    with lms.db.get_connection() as c:
        c.execute('UPDATE T_organizations SET lms_review=1')
    last = lambda org: lms.db._one('SELECT lms_last_refused FROM T_organizations WHERE id=?', (org,))['lms_last_refused']
    refused = lms.on13('57', teacher=True, custom=custom)
    assert refused.status_code == 403 and 'LMS origin with the administrator' in refused.text
    assert last(ORG_A) == 'moodle.school.example' and last(ORG_B) is None and not entries.opened
    lms_review.confirm(lms.db, ORG_A, 'moodle.school.example')
    if custom is None:
        assert lms.on13('57', teacher=True).json()['activity'] == '57'


@pytest.mark.parametrize('custom', [
    {'lamb_tool': 'creator', 'organization': 'alpha'}, {'lamb_tool': 'assistant', 'assistant': 'pub-alpha'}, None])
def test_a_tool_that_names_the_lms_differently_is_told_what_to_correct(entries, custom):
    lti_access.save_settings(entries.lms.db, ORG_A, {'locked_instances': ['moodle.school.example']})
    refused = entries.lms.on13('new-link', guid='site-id', teacher=True, custom=custom)
    assert refused.status_code == 403 and 'calls itself “site-id”' in refused.text and not entries.opened


@pytest.mark.parametrize('custom', [
    {'lamb_tool': 'creator', 'organization': 'beta'}, {'lamb_tool': 'assistant', 'assistant': 'pub-beta'}, None])
def test_a_platform_suggests_nothing_for_an_organization_its_registration_does_not_list(entries, custom):
    lms = entries.lms
    lms.activity('57', organization=ORG_B)
    with lms.db.get_connection() as c:
        c.execute('UPDATE T_organizations SET lms_review=1')
    refused = lms.on13('57', teacher=True, custom=custom)
    assert 'LMS origin' not in refused.text
    assert lms.db._one('SELECT lms_last_refused FROM T_organizations WHERE id=?', (ORG_B,))['lms_last_refused'] is None


@pytest.mark.parametrize('key', ['pub-beta', 'nothing-published', ''])
def test_an_assistant_of_another_organization_or_not_published_gets_a_page(entries, key):
    response = entries.lms.on13('assistant-link', custom={'lamb_tool': 'assistant', 'assistant': key})
    assert response.status_code == 404 and 'published assistant' in response.text and not entries.opened


def test_without_custom_parameters_the_launch_is_an_activity_as_before(entries):
    entries.lms.activity('57', '["1.1", "moodle.school.example"]')
    assert entries.lms.on13('57').json()['activity'] == '57'


@pytest.mark.asyncio
async def test_one_published_assistant_signs_in_the_same_student_on_both_versions(monkeypatch):
    from lamb.modules.chat import student
    seen = []
    def native_launch(username, key, subject, installation, resource, *, session_instance, embedded, locale):
        seen.append((subject, installation, resource, embedded, locale))
        return session_instance or installation
    monkeypatch.setattr(student, 'published_launch', native_launch)
    args = dict(subject='42', installation='school', resource='lesson')
    old = await lti_users_router.open_published_assistant('ana', 'pub-alpha', **args)
    modern = await lti_users_router.open_published_assistant('ana', 'pub-alpha', **args, session_instance='registered-handle', embedded=True, locale='ca')
    assert seen == [('42', 'school', 'lesson', False, ''), ('42', 'school', 'lesson', True, 'ca')]
    assert (old, modern) == ('school', 'registered-handle')
