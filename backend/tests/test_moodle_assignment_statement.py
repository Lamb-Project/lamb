"""The evaluator design read must see only one assignment and never grade a user."""
import json
from urllib.parse import parse_qs

import pytest
import respx
from httpx import Response
from moodle_cli.client.http import MoodleHTTPClient

from lamb.moodle.assignment_statement import _field
from lamb.moodle.contract import prepare_moodle
from lamb.moodle.reads import execute_read
from lamb.moodle.scoped_reads import execute_scoped_read


@pytest.fixture
def school():
    assignment = {'id': 42, 'course': 10, 'cmid': 33, 'name': 'Lab 1',
                  'intro': '<p>Show <strong>actual</strong> output.</p><img src="private.png">',
                  'introformat': 1, 'activity': 'Line 1\n    Line 2\n', 'activityformat': 2,
                  'introattachments': [{'filename': 'private.pdf', 'url': 'private'}],
                  'submissionstatement': 'An unrelated declaration, private'}
    modules = [{'id': 33, 'instance': 42, 'modname': 'assign', 'name': 'Lab 1'}]
    profile = {'id': 7, 'roles': [{'shortname': 'editingteacher'}]}
    rows = [assignment, dict(assignment, id=43, intro='private')]
    responses = {
        'core_enrol_get_users_courses': [{'id': 10, 'shortname': 'a', 'fullname': 'A'}],
        'core_user_get_course_user_profiles': [profile],
        'core_course_get_contents': [{'id': 11, 'name': 'Activities', 'modules': modules}],
        'mod_assign_get_assignments': {'courses': [{'id': 10, 'assignments': rows},
                                                   {'id': 12, 'assignments': [dict(assignment, course=12, intro='private')]}],
                                       'warnings': [{'message': 'private'}]},
    }
    calls = []

    def answer(request):
        payload = parse_qs(request.content.decode())
        fn = payload['wsfunction'][0]
        if fn == 'mod_assign_get_assignments':
            assert payload['courseids[0]'] == ['10']
            assert 'courseids[1]' not in payload
        calls.append(fn)
        return Response(200, json=responses[fn])

    with respx.mock() as router, MoodleHTTPClient('https://moodle.test', 'fixture', readonly=True) as client:
        router.post('https://moodle.test/webservice/rest/server.php').mock(side_effect=answer)
        context = {'course_id': 10}

        def read(id=42):
            spec, params = prepare_moodle(f'moodle assign statement {id}')
            assert spec.policy == 'auto'
            return execute_scoped_read(client, spec.key, params, owner_moodle_id=7, context=context)

        yield read, client, context, profile, modules, rows, calls


def test_only_selected_text_and_omissions_are_returned(school):
    read, client, context, profile, modules, rows, calls = school
    result = read()
    assert result['course_module_id'] == 33 and result['assignment_id'] == 42
    assert 'private' not in json.dumps(result)
    assert 'Show **actual** output.' in result['description']['text']
    assert result['description']['omissions_or_changes'] == {'images': 1}
    assert result['activity_instructions']['text'] == rows[0]['activity']
    assert result['omitted_files'] == {'introfiles': None, 'introattachments': 1, 'activityattachments': None}
    assert result['teacher_confirmation_required'] and result['warnings_present']
    assert set(context) == {'course_id'}
    assert calls[-1] == 'mod_assign_get_assignments'
    calls.clear()
    profile['roles'][0]['shortname'] = 'student'
    with pytest.raises(PermissionError):
        read()
    assert 'mod_assign_get_assignments' not in calls


def test_unscoped_or_wrong_activity_cannot_return_any_text(school):
    read, client, context, profile, modules, rows, calls = school
    with pytest.raises(PermissionError):
        execute_read(client, 'assign.statement', {'assign_id': 42}, owner_moodle_id=7)
    with pytest.raises(PermissionError):
        read(33)  # course module ID, not assignment ID
    modules[0]['modname'] = 'book'
    with pytest.raises(PermissionError):
        read()
    context.clear()
    with pytest.raises(PermissionError):
        read()
    assert 'mod_assign_get_assignments' not in calls


@pytest.mark.parametrize('change', ['course', 'id', 'cmid', 'duplicate', 'duplicate_module'])
def test_response_has_to_match_the_verified_instance(school, change):
    read, client, context, profile, modules, rows, calls = school
    if change == 'duplicate':
        rows.append(rows[0])
    elif change == 'duplicate_module':
        modules.append(dict(modules[0], id=44))
    else:
        rows[0][change] = 100
    with pytest.raises(PermissionError):
        read()


def test_missing_description_is_different_from_an_empty_field(school):
    read, client, context, profile, modules, rows, calls = school
    del rows[0]['activity']
    rows[0]['intro'] = ''
    result = read()
    assert result['activity_instructions'] == {'status': 'not_returned'}
    assert result['description'] == {'status': 'empty'}


def test_never_follow_or_return_link_targets():
    row = {'intro': '<a href="https://moodle.test/file?token=private">read this</a><script>private</script>'}
    result = _field(row, 'intro')
    assert result['text'] == 'read this'
    assert result['omissions_or_changes'] == {'link_targets': 1, 'active_content': 1}


@pytest.mark.parametrize('content,status', [
    ('<img src="private">', 'no_readable_text'),
    ('https://moodle.test/tokenpluginfile.php/private', 'protected_link_in_text'),
    ('<p>https://moodle.test/pluginfile.php?a=1&amp;access_token=private</p>', 'protected_link_in_text'),
    ('x' * 262145, 'too_large'), (123, 'unreadable')], ids=['image', 'protected', 'query', 'large', 'invalid'])
def test_missing_or_unusable_text_is_explicit(content, status):
    assert _field({'intro': content}, 'intro') == {'status': status}


@pytest.mark.parametrize('extra', ['', '0', '-1', 'abc', '42 --user-id 8', '42 --course-id 14', '42 43'])
def test_only_one_positive_assignment_id(extra):
    with pytest.raises(ValueError):
        prepare_moodle('moodle assign statement ' + extra)
