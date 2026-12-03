"""The actual conversation creation route persists an authorized administrative context."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI

from lamb.aac import router
from lamb.admin import session as administration
from tests.test_admin_changes import fixture  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize('selection,expected_status', [
    ({'mode': 'org-admin', 'org': 'science'}, 200),
    ({'mode': 'admin'}, 403),
    ({'mode': 'org-admin', 'org': 'arts'}, 403),
])
async def test_create_session_validates_scope_before_persisting(fixture, monkeypatch, selection, expected_status):
    app = FastAPI()
    app.include_router(router.router, prefix='/creator')
    auth = SimpleNamespace(user={'id': 2, 'email': 'fixture@example.invalid'}, organization={'id': 2})
    app.dependency_overrides[router.get_auth_context] = lambda: auth
    original = administration.context_for
    monkeypatch.setattr(administration, 'context_for', lambda actor, value: original(actor, value, fixture.store))
    from lamb.aac import learning_scenarios
    monkeypatch.setattr(learning_scenarios, 'ScenarioStore', lambda _: SimpleNamespace(selection=lambda _: None))
    async def initialize(_, state, *args, **kwargs):
        return dict(state, brief={}, response_language_policy={'effective_language': 'en'})
    knowledge = AsyncMock(side_effect=initialize)
    monkeypatch.setattr(router, '_initialize_session_knowledge', knowledge)
    manager = Mock()
    manager.create_session.return_value = {'id': 'admin-session', 'created_at': 1}
    monkeypatch.setattr(router, 'AACSessionManager', lambda: manager)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        result = await client.post('/creator/aac/sessions', json={'administration': selection})
    assert result.status_code == expected_status
    if expected_status == 200:
        assert result.json()['administration'] == selection
        assert manager.update_conversation.call_args.kwargs['skill_info']['administration'] == selection
        assert manager.update_conversation.call_args.kwargs['conversation'] == []
    else:
        manager.create_session.assert_not_called()
        knowledge.assert_not_awaited()
