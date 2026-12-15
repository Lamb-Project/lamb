"""Verify the actual completion runner and HTTP transport before the connector boundary."""
import asyncio
import json
import sqlite3
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from lamb.completions import main as runner, prompt_filters as filters
from lamb.completions.pps.simple_augment import prompt_processor
from lamb.completions.filter_state import Conversation, migrate
from lamb.lamb_classes import Assistant
from tests.test_prompt_filters import config
from tests.access_key_fixture import open_key


@pytest.fixture
def scenario(tmp_path):
    path = tmp_path / 'integration.db'
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE T_lamb_chats (id TEXT, user_id INTEGER, assistant_id INTEGER, chat TEXT)')
        conn.execute("INSERT INTO T_lamb_chats VALUES ('chat', 7, 5, '{}')")
        migrate(conn.cursor(), 'T_')
    model = Assistant(id=5, organization_id=9, name='Interview', description='', owner='qa@example.invalid',
        api_callback=json.dumps(config()), system_prompt='Age {{RANDOM:25-70}}', prompt_template='{user_input}',
        pre_retrieval_endpoint='', post_retrieval_endpoint='', RAG_endpoint='', RAG_Top_k=3, RAG_collections='')
    metadata = {**config(), 'connector': 'bypass', 'llm': 'test', 'rag_processor': 'no_rag'}
    connector = AsyncMock(return_value={'choices': [{'message': {'role': 'assistant', 'content': 'hello'}}]})
    manager = N(table_prefix='T_', get_connection=lambda: sqlite3.connect(path))
    with patch.object(runner, 'get_assistant_details', return_value=model), \
         patch.object(runner, 'resolve_completion_config', return_value=metadata), \
         patch.object(runner, 'load_and_validate_plugins', return_value=({'simple_augment': prompt_processor}, {'bypass': connector}, {})), \
         patch.object(runner, 'get_rag_context', new=AsyncMock(return_value=None)), \
         patch('lamb.database_manager.LambDatabaseManager', return_value=manager):
        yield model, metadata, connector, manager, path


def test_runner_reuses_scenario_and_preserves_multimodal_request(scenario):
    model, metadata, connector, _, _ = scenario
    body = {'messages': [{'role': 'user', 'content': 'Question {{RANDOM:1-2}}'}]}
    async def run():
        with patch.object(filters.secrets, 'randbelow', return_value=4) as draw:
            for _ in range(3):
                response = await runner.run_lamb_assistant(body, 5, conversation=Conversation('creator', 'chat', '7'), key=open_key())
                assert response.status_code == 200
                assert connector.call_args.kwargs['messages'][0]['content'] == 'Age 29'
                assert connector.call_args.kwargs['messages'][-1]['content'].strip() == 'Question {{RANDOM:1-2}}'
            metadata.pop('prompt_filters')
            model.system_prompt = 'Teacher changed the template'
            await runner.run_lamb_assistant(body, 5, conversation=Conversation('creator', 'chat', '7'), key=open_key())
            assert connector.call_args.kwargs['messages'][0]['content'] == 'Age 29'
            draw.assert_called_once()
    asyncio.run(run())


def test_missing_continuation_and_failed_storage_never_contact_connector(scenario):
    _, _, connector, manager, _ = scenario
    body = {'messages': [{'role': 'assistant', 'content': 'Previous answer'}, {'role': 'user', 'content': 'Hi'}]}
    async def run():
        with pytest.raises(HTTPException) as missing:
            await runner.run_lamb_assistant(body, 5, key=open_key())
        assert missing.value.status_code == 409
        manager.get_connection = lambda: None
        with pytest.raises(HTTPException) as unavailable:
            await runner.run_lamb_assistant(body, 5, conversation=Conversation('creator', 'chat', '7'), key=open_key())
        assert unavailable.value.status_code == 503
        connector.assert_not_awaited()
    asyncio.run(run())


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("metadata", [{"task": "title_generation"}, {"task": "tags_generation"}, "invalid"])
def test_auxiliary_task_does_not_create_state_or_select_a_model(scenario, stream, metadata):
    _, _, connector, _, path = scenario
    body = {"metadata": metadata, "stream": stream, "messages": [{"role": "user", "content": "Title"}]}
    with pytest.raises(HTTPException) as error:
        asyncio.run(runner.run_lamb_assistant(body, 5, conversation=Conversation("creator", "chat", "7"), key=open_key()))
    assert error.value.status_code == 400
    assert ("metadata.task" if isinstance(metadata, dict) else "metadata") in error.value.detail
    connector.assert_not_awaited()
    runner.get_rag_context.assert_not_awaited()
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM T_prompt_filter_states").fetchone()[0] == 0


def test_a_title_question_uses_the_selected_assistant(scenario, capfd, caplog):
    _, _, connector, _, path = scenario
    text = "### Task:\nGenerate a title for this conversation."
    body = {"metadata": {"source": "lesson"}, "messages": [{"role": "user", "content": text}]}
    with patch.object(filters.secrets, "randbelow", return_value=4):
        response = asyncio.run(runner.run_lamb_assistant(
            body, 5, conversation=Conversation("creator", "chat", "7"), key=open_key()))
    assert response.status_code == 200
    runner.get_rag_context.assert_awaited_once()
    connector.assert_awaited_once()
    messages = connector.call_args.kwargs["messages"]
    assert messages[0]["content"] == "Age 29"
    assert messages[-1]["content"].strip() == text
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM T_prompt_filter_states").fetchone()[0] == 1
    assert "[task_routing]" not in capfd.readouterr().out
    assert "qa@example.invalid" not in caplog.text


def test_facade_preserves_verified_conversation_and_multimodal_content():
    """A conversation of the one store, named by the caller's key: the stored history is the
    history, the new multimodal message is stored as sent, and the runner works under the key."""
    import main as facade
    from contextlib import closing
    from fastapi.responses import StreamingResponse
    from lamb import conversations
    from lamb.database_manager import LambDatabaseManager
    import time, uuid
    from dataclasses import replace
    db = LambDatabaseManager()
    p = db.table_prefix
    assistant_id = db.add_assistant(Assistant(name='Facade ' + uuid.uuid4().hex[:6], organization_id=1,
        owner='facade@example.invalid', api_callback='{}', description='', system_prompt='Teach.',
        prompt_template='{user_input}', pre_retrieval_endpoint='', post_retrieval_endpoint='', RAG_endpoint='',
        RAG_Top_k=0, RAG_collections=''))
    with closing(db.get_connection()) as c, c:
        key_id = c.execute(f"INSERT INTO {p}access_keys (origin, organization_id, owner_user_id, created_at) "
                           "VALUES ('creator_session', 1, ?, ?)", (900000 + assistant_id, int(time.time()))).lastrowid
    key = replace(open_key(owner_user_id=7), id=key_id)
    with closing(db.get_connection()) as c, c:
        cid = conversations.new(c, p, key, assistant_id)
    seen = {}

    async def completion(request, assistant, **kwargs):
        seen.update(request=request, conversation=kwargs.get('conversation'), key=kwargs.get('key'))
        async def body():
            yield 'data: ' + json.dumps({'choices': [{'delta': {'content': 'Seen'}, 'finish_reason': None}]}) + '\n\n'
            yield 'data: ' + json.dumps({'choices': [{'delta': {}, 'finish_reason': 'stop'}]}) + '\n\n'
            yield 'data: [DONE]\n\n'
        return StreamingResponse(body(), media_type='text/event-stream')
    messages = [{'role': 'user', 'content': 'An earlier turn the caller resends'},
                {'role': 'user', 'content': [{'type': 'text', 'text': 'Hi'},
                 {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,abc'}}]}]
    from lamb.completions import main as runner
    with patch.object(facade, '_resolve_facade_identity', return_value=key), \
         patch.object(facade, 'helper_get_assistant_id', return_value=assistant_id), \
         patch.object(runner, 'run_lamb_assistant', completion):
        response = TestClient(facade.app).post('/v1/chat/completions', json={
            'model': f'lamb_assistant.{assistant_id}', 'messages': messages, 'conversation_id': cid, 'stream': False})
    assert response.status_code == 200, response.text
    assert response.json()['choices'][0]['message']['content'] == 'Seen'
    assert seen['conversation'] == Conversation('core', cid, str(key.id)) and seen['key'] == key
    assert seen['request']['messages'] == [messages[-1]]        # the resent earlier turn is not used
    with closing(db.get_connection()) as c:
        c.row_factory = __import__('sqlite3').Row
        stored = conversations.read(c, db.table_prefix, key, cid)['messages']
    assert [m['role'] for m in stored] == ['user', 'assistant'] and stored[0]['content'] == 'Hi'


def test_retired_pipeline_callback_is_absent():
    import main as facade
    assert not any(route.path.endswith("/filter/inlet") for route in facade.app.routes)
