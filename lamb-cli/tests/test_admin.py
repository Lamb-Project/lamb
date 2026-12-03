import json
from unittest.mock import patch

from typer.testing import CliRunner

from lamb_cli.main import app

runner = CliRunner()
ROOT = 'http://test-server:9099/creator/admin/control'
CHANGE = 'adm_' + 'a' * 32


def test_menu_uses_authenticated_server_scope(httpx_mock, mock_token, mock_server_url):
    httpx_mock.add_response(url=ROOT + '/menu?mode=admin&org=science', json={
        'mode': 'admin', 'organization': {'name': 'Science'}, 'settings': [], 'human_forms': []})
    result = runner.invoke(app, ['admin', 'menu', '--mode', 'admin', '--org', 'science', '-o', 'json'])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)['mode'] == 'admin'
    assert httpx_mock.get_request().headers['Authorization'] == 'Bearer test-token-abc123'
    assert 'test-token-abc123' not in result.output


def test_propose_never_calls_an_execution_endpoint(httpx_mock, mock_token, mock_server_url):
    httpx_mock.add_response(method='POST', url=ROOT + '/proposals', json={
        'id': CHANGE, 'status': 'pending', 'changes': [{'field': 'enabled', 'before': False, 'after': True}],
        'review_url': '/admin-review?change=' + CHANGE})
    result = runner.invoke(app, ['admin', 'settings', 'propose', 'creator-api', '--changes', '{"enabled":true}'])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)['status'] == 'pending'
    assert json.loads(httpx_mock.get_request().content) == {
        'section': 'creator-api', 'changes': {'enabled': True}, 'mode': 'org-admin'}
    assert len(httpx_mock.get_requests()) == 1


def test_human_form_can_open_without_handling_input(httpx_mock, mock_token, mock_server_url):
    httpx_mock.add_response(url=ROOT + '/forms/providers?mode=org-admin&org=science', json={
        'url': '/org-admin?org=science&view=settings&section=api', 'human_only': True})
    with patch('lamb_cli.commands.admin.webbrowser.open') as browser:
        result = runner.invoke(app, ['admin', 'form', 'providers', '--org', 'science', '--open'])
    assert result.exit_code == 0, result.output
    browser.assert_called_once_with('http://test-server:9099/org-admin?org=science&view=settings&section=api')


def test_no_approve_or_bypass_command():
    for arguments in [['admin', 'approve', CHANGE], ['admin', 'propose', 'creator-api', '--yes'],
                      ['admin', 'form', 'providers', '--api-key', 'SECRET_VALUE']]:
        result = runner.invoke(app, arguments)
        assert result.exit_code != 0


def test_paths_cannot_escape_the_safe_surface(mock_token, mock_server_url):
    result = runner.invoke(app, ['admin', 'read', '../changes/' + CHANGE + '/review'])
    assert result.exit_code != 0
    assert 'Use the identifier' in result.output


def test_invalid_change_json_has_no_values_in_error(mock_token, mock_server_url):
    result = runner.invoke(app, ['admin', 'propose', 'creator-api', '--changes', 'SECRET_VALUE'])
    assert result.exit_code != 0
    assert 'SECRET_VALUE' not in result.output
