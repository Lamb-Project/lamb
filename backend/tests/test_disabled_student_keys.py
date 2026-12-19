"""LMS activity status also applies to the student key service and its reports."""
from lamb.token_dealer import lti
from tests.test_token_dealer_lti import env, LTI_ACTIVITY, PREFIX
from tests.test_token_dealer_reports import _course


def test_archived_class_closes_existing_report_and_student_list(env):
    _, teacher, _ = _course(env)
    env.store.db.get_lti_activity_by_resource_link = lambda rid: {**LTI_ACTIVITY, 'status': 'archived'}
    for route in ('/students', '/usage.csv'):
        assert env.client.post(PREFIX + route, data={'token': teacher}).status_code == 404
    assert env.client.get(PREFIX + '/manage', params={'token': teacher}).status_code == 404


def test_archived_class_closes_existing_learner_page_and_key_issuance(env):
    _, _, student = _course(env)
    env.store.db.get_lti_activity_by_resource_link = lambda rid: {**LTI_ACTIVITY, 'status': 'archived'}
    assert env.client.get(PREFIX + '/student', params={'token': student}).status_code == 404
    assert env.client.post(PREFIX + '/issue',
                           data={'token': student, 'accept': lti.NOTICE_VERSION}).status_code == 404
