"""A launch LAMB cannot open, and a grade that cannot be returned, say what to do (#586)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lamb import lti_creator_router, lti_problem, lti_router
from lamb.modules.file_evaluation.lti_passback import LTIGradePassback


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(lti_router.manager, 'get_lti_credentials', lambda: ('the-expected-key', 'the-secret'))
    monkeypatch.setattr(lti_creator_router.db_manager, 'get_organization_by_lti_consumer_key', lambda key: None)
    app = FastAPI()
    app.include_router(lti_router.router, prefix='/lamb/v1/lti')
    app.include_router(lti_creator_router.router, prefix='/lamb/v1/lti_creator')
    return TestClient(app)


def test_a_wrong_key_gets_a_page_a_person_can_act_on(client):
    response = client.post('/lamb/v1/lti/launch', data={'oauth_consumer_key': 'key-from-moodle', 'resource_link_id': '5', 'user_id': '3'})
    assert response.status_code == 401 and response.headers['content-type'].startswith('text/html')
    assert 'LAMB could not open this activity' in response.text and 'key-from-moodle' in response.text
    assert 'Admin → LTI Settings' in response.text and 'LMS administrator' in response.text
    # Neither the key LAMB expects nor the secret is shown, and the answer is not a line of JSON.
    assert 'the-expected-key' not in response.text and 'the-secret' not in response.text and '"detail"' not in response.text


def test_a_wrong_secret_gets_its_own_page(client):
    response = client.post('/lamb/v1/lti/launch', data={'oauth_consumer_key': 'the-expected-key', 'oauth_signature': 'forged',
                                                       'resource_link_id': '5', 'user_id': '3'})
    assert response.status_code == 401 and 'do not have the same secret' in response.text
    assert 'the-secret' not in response.text


@pytest.mark.parametrize('form,headers,words', [
    ({'launch_presentation_locale': 'ca-ES'}, {}, 'LAMB no ha pogut obrir aquesta activitat'),
    ({'launch_presentation_locale': 'es'}, {}, 'LAMB no ha podido abrir esta actividad'),
    ({'launch_presentation_locale': 'eu'}, {}, 'LAMBek ezin izan du jarduera hau ireki'),
    ({}, {'Accept-Language': 'fr-FR, es;q=0.8'}, 'LAMB no ha podido abrir esta actividad'),
    ({'launch_presentation_locale': 'xx'}, {'Accept-Language': 'zz'}, 'LAMB could not open this activity'),
])
def test_the_page_speaks_the_language_of_the_launch(client, form, headers, words):
    response = client.post('/lamb/v1/lti/launch', data={'oauth_consumer_key': 'k', **form}, headers=headers)
    assert response.status_code == 401 and words in response.text


def test_the_key_the_lms_sent_cannot_inject_markup(client):
    response = client.post('/lamb/v1/lti/launch', data={'oauth_consumer_key': '<script>alert(1)</script>' + 'x' * 200})
    assert '<script>alert(1)' not in response.text and '&lt;script&gt;' in response.text
    assert 'x' * 81 not in response.text


def test_the_organizations_creator_tool_says_no_organization_uses_the_key(client):
    response = client.post('/lamb/v1/lti_creator/launch', data={'oauth_consumer_key': 'unknown-org-key', 'user_id': '3'})
    assert response.status_code == 401 and 'No organization in this LAMB uses it' in response.text and 'unknown-org-key' in response.text


def test_every_language_has_every_text():
    keys = set(lti_problem.TEXTS['en'])
    for code, texts in lti_problem.TEXTS.items():
        assert set(texts) == keys, code
        assert all(len(texts[k]) == 3 for k in keys - {'title', 'anyone'}), code


@pytest.mark.parametrize('message,code', [
    ('No lis_outcome_service_url on activity', 'no_grade_service'),
    ('LTI credentials not configured', 'lti_not_configured'),
    ('No graded submissions with a grade-return target', 'no_targets'),
    ('Connection error: HTTPSConnectionPool(host="localhost")', 'lms_unreachable'),
    ('Moodle outcome XML not success: <imsx_description>Message signature not valid</imsx_description>', 'lms_refused_signature'),
    ('Learner has no validated LTI 1.3 grade target; relaunch from the LMS', 'student_must_reopen'),
    ('The LMS did not grant AGS score permission; enable grades and relaunch', 'grades_not_enabled'),
    ('The LMS supplied no grade column; configure grades and relaunch', 'grades_not_enabled'),
    ('HTTP 500', 'other'), (None, 'other'),
])
def test_a_grade_that_did_not_arrive_is_named(message, code):
    assert LTIGradePassback.problem_code(message) == code
