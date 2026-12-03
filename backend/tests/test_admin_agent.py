"""The real shell and confirmation controller, against the isolated HTTP/SQL service."""
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from tests.test_admin_api import api, fixture  # noqa: F401
from tests.test_aac_legacy import tool
from lamb.aac.agent.loop import AgentLoop
from lamb.aac.approval_controls import action_id
from lamb.aac.approvals import render_details
from lamb.aac.authorization import ActionAuthorizer, allowed_commands
from lamb.aac.liteshell.http_client import AsyncLambClient
from lamb.aac.liteshell.shell import LiteShell, prepare_command
from lamb.admin.store import encoded

COMMAND = 'lamb admin settings propose moodle --changes \'{"mode":"full","write_groups":["forum"]}\''


def build_agent(api):
    with patch.dict('sys.modules', {'main': SimpleNamespace(app=api)}):
        client = AsyncLambClient('2', session_id='session-a')
    shell = LiteShell(server_url='http://test', token='2', user_email='admin@example.test',
                      organization_id=2, user_id=2, session_id='session-a')
    shell._http_client = client
    shell.knowledge = {'state': {}}
    shell.allowed_commands = allowed_commands(['creator', 'org_admin'])
    agent = AgentLoop(shell=shell, llm_client=None, model='unused', session_id='session-a')
    return agent


@pytest.mark.asyncio
async def test_exact_review_and_human_reply_apply_once(api, fixture):
    agent = build_agent(api)
    try:
        assert (await agent._execute_tool(tool('lamb admin mode org-admin')))['success']
        queued = await agent._execute_tool(tool(COMMAND))
        assert queued['awaiting_user_confirmation'] is True
        review = agent.pending_action['admin_review']
        assert len(review['changes']) == 2
        rendered = render_details(agent.pending_action, 'en', False)
        assert all(text in rendered for text in ['Science', 'Access mode', 'Permitted write groups', 'readonly', 'full', 'forum'])
        assert 'SECRET_' not in rendered
        assert fixture.store.get(2, review['id'])['status'] == 'pending'
        with patch('lamb.admin.store.Store', return_value=fixture.store):
            await agent._resolve_pending_action('ok')
        assert fixture.store.get(2, review['id'])['status'] == 'applied'
        assert agent.pending_action is None
    finally:
        await agent.shell.close()


@pytest.mark.asyncio
async def test_auto_and_task_grants_cannot_cover_admin_changes(api, fixture):
    agent = build_agent(api)
    try:
        await agent._execute_tool(tool('lamb admin mode org-admin'))
        agent.authorizer = ActionAuthorizer({'admin.propose': 'auto'})
        work = SimpleNamespace(normalize=AsyncMock(side_effect=lambda command: command),
                               covered=Mock(return_value=True), execute=AsyncMock(), save=Mock())
        agent.auto_work = work
        result = await agent._execute_tool(tool(COMMAND))
        assert result['awaiting_user_confirmation'] is True
        work.covered.assert_not_called()
        work.execute.assert_not_awaited()
        review = agent.pending_action['admin_review']
        assert fixture.store.get(2, review['id'])['status'] == 'pending'
    finally:
        await agent.shell.close()


@pytest.mark.asyncio
async def test_rejection_and_edit_discard_the_durable_proposal(api, fixture):
    for decision in ('reject', 'edit'):
        agent = build_agent(api)
        try:
            await agent._execute_tool(tool('lamb admin mode org-admin'))
            await agent._execute_tool(tool(COMMAND))
            review = agent.pending_action['admin_review']
            agent.approval_decision = decision
            with patch('lamb.admin.store.Store', return_value=fixture.store):
                await agent._resolve_pending_action('no')
            assert fixture.store.get(2, review['id'])['status'] == 'rejected'
            assert agent.pending_action is None
        finally:
            await agent.shell.close()


@pytest.mark.asyncio
async def test_mode_filters_tools_and_can_be_ended(api):
    agent = build_agent(api)
    try:
        original = set(agent.shell.allowed_commands)
        assert (await agent._execute_tool(tool('lamb admin mode org-admin')))['success']
        assert 'assistant.update' not in agent.shell.allowed_commands
        assert 'frontend-manage.current' not in agent.shell.allowed_commands
        assert 'admin.propose' in agent.shell.allowed_commands
        help_result = await agent.shell.execute('lamb help')
        assert 'lamb admin propose' in help_result.data
        assert 'lamb assistant update' not in help_result.data
        assert not (await agent._execute_tool(tool('lamb assistant delete 1')))['success']
        assert (await agent._execute_tool(tool('lamb admin mode creator')))['success']
        assert agent.shell.allowed_commands == original
        assert (await agent.shell.execute('lamb admin status')).data['mode'] == 'creator'
    finally:
        await agent.shell.close()


@pytest.mark.asyncio
async def test_tampered_pending_review_cannot_authorize_original_values(api, fixture):
    agent = build_agent(api)
    try:
        await agent._execute_tool(tool('lamb admin mode org-admin'))
        await agent._execute_tool(tool(COMMAND))
        original = action_id(agent.pending_action)
        agent.pending_action['admin_review']['changes'][0]['after'] = 'readonly'
        assert action_id(agent.pending_action) != original
        change_id = agent.pending_action['admin_review']['id']
        with patch('lamb.admin.store.Store', return_value=fixture.store):
            await agent._resolve_pending_action('yes')
        assert fixture.store.get(2, change_id)['status'] == 'pending'
        assert agent.tool_audit[-1]['success'] is False
    finally:
        await agent.shell.close()


@pytest.mark.asyncio
async def test_rejected_secret_input_is_not_echoed_in_results_or_audit(api):
    agent = build_agent(api)
    agent.session_logger = SimpleNamespace(log_tool_call=Mock(), log=Mock())
    try:
        for command in [
            'lamb admin propose models --api-key SECRET_VALUE',
            'lamb admin SECRET_VALUE',
            'lamb admin propose models --changes \'{"api_key":"SECRET_VALUE"}\'',
        ]:
            result = await agent._execute_tool(tool(command))
            assert result['success'] is False
            assert 'SECRET_VALUE' not in encoded(result)
            assert 'SECRET_VALUE' not in encoded(agent.tool_audit)
            assert 'SECRET_VALUE' not in str(agent.session_logger.log_tool_call.call_args)
    finally:
        await agent.shell.close()


def test_roles_grammar_and_task_plan_boundary():
    from lamb.aac.auto_work import plan_step_refusal
    assert not any(key.startswith('admin.') for key in allowed_commands(['creator']))
    for layer in ('admin', 'org_admin'):
        assert 'admin.propose' in allowed_commands(['creator', layer])
    assert prepare_command(COMMAND)[0] == 'admin.propose'
    assert prepare_command('lamb admin changes status adm_' + 'a' * 32)[0] == 'admin.change'
    assert plan_step_refusal('admin.propose')
    for command in ['lamb admin approve adm_' + 'a' * 32,
                    'lamb admin read ../changes/a/review', 'lamb admin mode admin --yes']:
        with pytest.raises(ValueError):
            prepare_command(command)


def test_approval_id_changes_for_every_review_difference():
    action = {'command': COMMAND, 'admin_review': {'changes': [{'field': 'mode', 'after': 'full'}]}}
    changed = copy.deepcopy(action)
    changed['admin_review']['changes'][0]['after'] = 'readonly'
    assert action_id(action) != action_id(changed)
