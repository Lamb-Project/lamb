"""An advertised Moodle command must support discovery before a guide or an approval."""
import asyncio
import copy
import json
from unittest.mock import patch

import pytest
import respx
from httpx import Response

from lamb.aac.agent.loop import _extract_artifacts
from lamb.aac.authorization import allowed_commands
from lamb.aac.liteshell.shell import LiteShell, prepare_command
from lamb.moodle.runtime import attach_to_agent
from tests.test_aac_auto_work import agent
from tests.test_aac_legacy import message, tool, turn
from tests.test_aac_unguided_commands import PackWithout, is_moodle, prepared, unguided
from tests.test_moodle_runtime import runtime
from tests.test_moodle_store import stores  # noqa: F401


def connected(rt):
    return LiteShell('', '', 'fixture@test', 1, user_id=7, moodle=rt, allowed_commands=rt.available())


def test_each_available_operation_has_read_only_help(stores):
    rt = runtime(stores)
    rt.store.configure({'enabled': True, 'base_url': 'https://moodle.test', 'mode': 'full',
                        'write_groups': ['forum'], 'allow_grade_write': True})
    shell = connected(rt)
    keys = rt.available()
    assert {'moodle.assign.grade', 'moodle.forum.post', 'moodle.forum.reply'} <= keys
    assert {'moodle.course.list', 'moodle.import.course', 'moodle.chart.read',
            'moodle.file.read', 'moodle.news'} <= keys

    async def check():
        for key in sorted(keys):
            name = key.replace('.', ' ')
            assert prepare_command('lamb ' + name + ' --help') == (key, [], {}, True)
            result = await shell.execute(name + ' --help')
            assert result.success, (name, result.error)
            assert result.data['command'] == key
            assert 'Usage: ' + name in result.data['help']
            assert 'Policy: ' in result.data['help']
            assert _extract_artifacts(name + ' --help', result) == []

    with patch.object(rt, 'execute', side_effect=AssertionError('help dispatched a read or a write')), \
         patch.object(rt, 'prepare_import', side_effect=AssertionError('help prepared a write')):
        asyncio.run(check())


@pytest.mark.parametrize('command,expected', [
    ('moodle course inventory --help', ('COURSE_ID', '--mimetype')),
    ('moodle forum activity -h', ('moodle news', '--course')),
    ('moodle file read --help', ('Usage:', 'Policy: auto')),
    ('lamb moodle import course --help', ('--module', '--new-library', 'Policy: ask')),
])
def test_syntax_comes_from_the_installed_parser_without_a_guide(stores, command, expected):
    result = asyncio.run(connected(runtime(stores)).execute(command))
    assert result.success, result.error
    for part in expected:
        assert part in result.data['help']


def test_help_obeys_scope_and_current_connection(stores):
    rt = runtime(stores)
    shell = connected(rt)
    assert 'moodle.assign.grade' not in rt.available()
    assert not asyncio.run(shell.execute('moodle assign grade --help')).success
    shell.allowed_commands.remove('moodle.course.list')
    assert not asyncio.run(shell.execute('moodle course list --help')).success
    shell.allowed_commands = None
    assert not asyncio.run(shell.execute('moodle assign grade --help')).success
    rt.store.disconnect()
    assert not asyncio.run(shell.execute('moodle course list --help')).success
    shell.moodle = None
    assert not asyncio.run(shell.execute('moodle course list --help')).success


def test_help_is_distinct_from_argument_values_and_never_relaxes_operation_validation():
    with pytest.raises(ValueError):
        prepare_command('moodle import course')
    with pytest.raises(ValueError):
        prepare_command('moodle unsupported list --help')
    with pytest.raises(ValueError):
        prepare_command('moodle course list --help', {'assistant'})
    with pytest.raises(ValueError):
        prepare_command('moodle course list --help --unknown')
    with pytest.raises(ValueError):
        prepare_command('moodle course list --help extra')
    assert prepare_command('moodle course list')[3] is False
    assert prepare_command('moodle course search -- --help')[3] is False


@pytest.mark.parametrize('operation', ['course', 'file', 'page', 'book', 'folder', 'refresh'])
def test_write_help_does_not_issue_an_approval_or_record_a_completed_write(stores, operation):
    rt = runtime(stores)
    a, _, _ = agent()
    a.shell.moodle = rt
    a.shell.allowed_commands = rt.available()
    before = copy.deepcopy(a.auto_work.state)
    with patch.object(rt, 'prepare_import', side_effect=AssertionError('prepared an import')):
        result = asyncio.run(a._execute_tool(tool(f'lamb moodle import {operation} --help')))
    assert result['success'], result
    assert f'moodle import {operation}' in result['data']['help']
    assert a.tool_audit[-1]['artifacts'] == []
    assert not a.pending_action and a.auto_work.state == before
    assert not asyncio.run(a._execute_tool(tool('moodle import course')))['success']


@respx.mock
def test_old_pack_can_recover_in_the_real_loop_using_live_help(stores):
    rt = runtime(stores)
    route = respx.post('https://moodle.test/webservice/rest/server.php').mock(return_value=Response(200, json=[]))
    a, _, _ = prepared(PackWithout(is_moodle), [
        message(tools=[tool('lamb moodle course list --unknown', ident='bad')]),
        message(tools=[tool('lamb moodle course list --help', ident='help')]),
        message(tools=[tool('lamb moodle course list', ident='read')]),
        message('No enrolled courses.'),
    ])
    a.shell = LiteShell('', '', 'fixture@test', 1, user_id=7, moodle=rt, allowed_commands=allowed_commands(['creator']))
    attach_to_agent(a, rt.store)
    a.shell.moodle = rt
    answer = asyncio.run(turn(a, False, 'What courses am I enrolled in?'))
    replies = [json.loads(m['content']) for m in a.conversation if m.get('role') == 'tool']
    assert [r['success'] for r in replies] == [False, True, True]
    assert 'Usage: moodle course list' in replies[1]['data']['help']
    assert len(route.calls) == 1 and not a.pending_action
    assert [e['outcome'] for e in unguided(a)] == ['succeeded']
    assert answer.endswith('No enrolled courses.')
