"""HTTP/agent boundaries using real proposal storage and a deterministic actor dependency."""
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI, Request
import httpx
import pytest

from tests.test_admin_changes import fixture  # noqa: F401


@pytest.fixture
def api(fixture):
    # Load a separate router instance with a test authentication dependency.
    # Production AuthContext initializes the whole application database; these
    # tests use only the real administrative tables, never a developer's stack.
    auth_module = ModuleType('lamb.auth_context')
    auth_module.AuthContext = SimpleNamespace

    async def current_actor(request: Request):
        token = request.headers.get('authorization', 'Bearer 2').removeprefix('Bearer ')
        return SimpleNamespace(user={'id': int(token)})

    auth_module.get_auth_context = current_actor
    file = Path(__file__).parents[1] / 'lamb/admin/router.py'
    spec = importlib.util.spec_from_file_location('lamb.admin._test_router', file)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'lamb.auth_context': auth_module}):
        spec.loader.exec_module(module)
    app = FastAPI()
    app.include_router(module.router, prefix='/creator/admin')
    app.dependency_overrides[module.store_for] = lambda: fixture.store
    return app


@pytest.mark.asyncio
async def test_cli_proposal_human_review_approval_receipt(api, fixture):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://test') as client:
        created = await client.post('/creator/admin/control/proposals', json={
            'section': 'moodle', 'changes': {'mode': 'full', 'write_groups': ['forum']}})
        assert created.status_code == 200
        proposal = created.json()
        path = '/creator/admin/control/changes/' + proposal['id']
        assert 'review_nonce' not in (await client.get(path)).json()
        refused = await client.post(path + '/approve', json={
            'digest': proposal['digest'], 'acknowledged_fields': ['mode', 'write_groups'], 'review_nonce': 'invented'})
        assert refused.status_code == 403
        review = (await client.get(path + '/review')).json()
        incomplete = await client.post(path + '/approve', json={
            'digest': review['digest'], 'acknowledged_fields': ['mode'], 'review_nonce': review['review_nonce']})
        assert incomplete.status_code == 409
        response = await client.post(path + '/approve', json={
            'digest': review['digest'], 'acknowledged_fields': ['mode', 'write_groups'], 'review_nonce': review['review_nonce']})
        assert response.json()['status'] == 'applied'
        assert (await client.get(path)).json()['status'] == 'applied'
        assert 'SECRET_' not in response.text


@pytest.mark.asyncio
async def test_agent_transport_cannot_obtain_or_use_human_approval(api, fixture):
    from lamb.aac.liteshell.http_client import AsyncLambClient, APIResponseError
    with patch.dict(sys.modules, {'main': SimpleNamespace(app=api)}):
        agent = AsyncLambClient('2', session_id='session-a')
    try:
        proposal = await agent.post('/creator/admin/control/proposals', json={
            'section': 'creator-api', 'changes': {'enabled': True}})
        path = '/creator/admin/control/changes/' + proposal['id']
        assert (await agent.get(path))['status'] == 'pending'
        for method, suffix in [(agent.get, '/review'), (agent.post, '/approve'), (agent.post, '/reject')]:
            with pytest.raises(APIResponseError) as error:
                await method(path + suffix, headers={'X-Lamb-Agent': 'false'})
            assert error.value.status_code == 403
        with fixture.db.get_connection() as connection:
            assert connection.execute('SELECT source_session FROM unit_admin_changes').fetchone()[0] == 'session-a'
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_bad_request_fields_never_echo_secrets(api):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://test') as client:
        for data in [
            {'api_key': 'SECRET_VALUE'},
            {'section': 'creator-api', 'changes': {'api_key': 'SECRET_VALUE'}},
            {'section': 'creator-api', 'changes': {'enabled': 'SECRET_VALUE'}},
            {'section': 'creator-api', 'changes': {'enabled': True}, 'source_session': 'SECRET_VALUE'},
            {'section': 'creator-api', 'changes': {'enabled': True}, 'mode': ['SECRET_VALUE']},
        ]:
            result = await client.post('/creator/admin/control/proposals', json=data)
            assert result.status_code in {400, 409}
            assert 'SECRET_VALUE' not in result.text


@pytest.mark.asyncio
async def test_http_scope_and_rejection(api):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://test') as client:
        assert (await client.get('/creator/admin/control/menu?mode=admin')).status_code == 403
        assert (await client.get('/creator/admin/control/settings/moodle?org=arts')).status_code == 403
        proposal = (await client.post('/creator/admin/control/proposals', json={
            'section': 'creator-api', 'changes': {'enabled': True}})).json()
        path = '/creator/admin/control/changes/' + proposal['id']
        assert (await client.get(path, headers={'Authorization': 'Bearer 3'})).status_code == 403
        assert (await client.post(path + '/reject')).json()['status'] == 'rejected'
        assert (await client.get(path + '/review')).status_code == 409
