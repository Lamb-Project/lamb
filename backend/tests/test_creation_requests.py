"""Rubric creation and preview recovery against a real file-backed SQLite database."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
import uuid

from fastapi import HTTPException
import pytest

from lamb.creation_request import CreationRequest
from lamb.evaluaitor.drafts import generate_once
from lamb.evaluaitor.rubric_database import RubricDatabaseManager
from lamb.migrations import MigrationRunner


@pytest.fixture
def store(tmp_path):
    db = RubricDatabaseManager.__new__(RubricDatabaseManager)
    db.db_manager = SimpleNamespace(table_prefix='t_', get_connection=lambda: sqlite3.connect(tmp_path / 'db'))
    with closing(db.db_manager.get_connection()) as conn, conn:
        MigrationRunner(db.db_manager)._migration_60(conn.cursor())
        conn.execute("""CREATE TABLE t_rubrics (id INTEGER PRIMARY KEY, rubric_id TEXT UNIQUE,
            organization_id INTEGER, owner_email TEXT, title TEXT, description TEXT, rubric_data TEXT,
            is_public INTEGER, is_showcase INTEGER DEFAULT 0, parent_rubric_id TEXT,
            created_at INTEGER, updated_at INTEGER)""")
    return db


def request(number, user=7, content='One', op='rubric.create', member=4):
    team = SimpleNamespace(team={'member_id': member, 'team_id': 3})
    req = SimpleNamespace(headers={'Idempotency-Key': number}, state=SimpleNamespace(team_auth=team))
    return CreationRequest.read(req, {'id': user, 'organization_id': 1}, op, content)


def test_lost_reply_parallel_saves_and_deleted_target(store):
    number = str(uuid.uuid4())
    def save(creation):
        return store.create_rubric({'title': 'One'}, 'owner@example.test', 1, creation=creation)
    original = request(number)
    with ThreadPoolExecutor(2) as pool:
        first, replay = pool.map(save, [original, original])
    assert first == replay == save(original)
    with pytest.raises(HTTPException) as conflict:
        save(request(number, content='Another'))
    assert conflict.value.status_code == 409
    with closing(store.db_manager.get_connection()) as conn, conn:
        assert conn.execute("SELECT COUNT(*) FROM t_rubrics").fetchone()[0] == 1
        conn.execute("DELETE FROM t_rubrics")
    with pytest.raises(HTTPException) as deleted:
        save(original)
    assert deleted.value.status_code == 410
    assert len({save(c)['rubric_id'] for c in (request(number, 8), request(number, member=5),
                request(number, op='rubric.duplicate'), None, None)}) == 5
    with pytest.raises(HTTPException) as invalid:
        request('invalid')
    assert invalid.value.status_code == 422


def test_receipt_and_creation_roll_back_together(store):
    with closing(store.db_manager.get_connection()) as conn, conn:
        conn.execute("""CREATE TRIGGER reject_receipt BEFORE INSERT ON t_creation_requests
            BEGIN SELECT RAISE(ABORT, 'no room'); END""")
    with pytest.raises(Exception, match='no room'):
        store.create_rubric({'title': 'One'}, 'owner@example.test', 1, creation=request(str(uuid.uuid4())))
    with closing(store.db_manager.get_connection()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM t_rubrics').fetchone()[0] == 0


def test_generation_reserves_once_and_reopens_a_draft(store):
    db = store.db_manager
    creation = request(str(uuid.uuid4()), op='rubric.generate')
    started, release = Event(), Event()
    def generate():
        started.set()
        assert release.wait(5)
        return {'success': True, 'rubric': {'title': 'A', 'criteria': []}, 'explanation': 'Prepared',
                'prompt_used': 'private'}
    billed = Mock(side_effect=generate)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(generate_once, db, creation, billed)
        try:
            assert started.wait(5)
            with pytest.raises(HTTPException) as busy:
                generate_once(db, creation, billed)
            assert busy.value.status_code == 409 and busy.value.headers.get('Retry-After')
        finally:
            release.set()
        saved = first.result()
    replay = generate_once(db, creation, billed)
    assert replay['rubric'] == saved['rubric'] and 'prompt_used' not in replay
    billed.assert_called_once()
    with closing(db.get_connection()) as conn:
        assert 'private' not in str(conn.execute('SELECT * FROM t_rubric_drafts').fetchall())
        assert 'private' not in str(conn.execute('SELECT * FROM t_creation_requests').fetchall())


@pytest.mark.asyncio
async def test_route_lost_response_and_mismatched_form(store, monkeypatch):
    from creator_interface.evaluaitor_router import create_rubric
    from lamb.evaluaitor import rubric_service
    from starlette.requests import Request
    monkeypatch.setattr(rubric_service, 'RubricDatabaseManager', lambda: store)
    monkeypatch.setattr(rubric_service, 'prepare_new_rubric', lambda name, *args: {'title': name})
    auth = SimpleNamespace(user={'id': 42, 'email': 'teacher@example.test', 'organization_id': 1})
    key = str(uuid.uuid4()).encode()
    async def save(name):
        req = Request({'type': 'http', 'headers': [(b'idempotency-key', key)]})
        return await create_rubric(req, name, '', '', '', 'points', 10, '[]', auth)
    saved = await save('One')
    assert (await save('One'))['rubric']['rubric_id'] == saved['rubric']['rubric_id']
    with pytest.raises(HTTPException) as conflict:
        await save('Another')
    assert conflict.value.status_code == 409


@pytest.mark.asyncio
async def test_liteshell_retries_the_same_number():
    import httpx
    from lamb.aac.liteshell.shell import LiteShell
    from lamb.aac.liteshell.http_client import AsyncLambClient
    numbers = []
    def handler(req):
        numbers.append(uuid.UUID(req.headers['Idempotency-Key']))
        if len(numbers) == 1:
            raise httpx.ReadTimeout('lost')
        return httpx.Response(200, json={'success': True, 'rubric': {'rubric_id': str(uuid.uuid4())}})
    shell = LiteShell('unused', 'fixture-token', 'teacher@example.test', 1, user_id=2, session_id='fixture')
    shell._http_client = AsyncLambClient.__new__(AsyncLambClient)
    async with httpx.AsyncClient(base_url='http://test', transport=httpx.MockTransport(handler)) as client:
        shell._http_client._client = client
        result = await shell.execute("""lamb rubric create Lab --criteria '[{"name":"Evidence","weight":100}]'""")
        assert result.success and len(numbers) == 2 and numbers[0] == numbers[1]


def test_sweep_removes_expired_drafts_and_numbers_only(store):
    from lamb.creation_request import expire_creations
    db = store.db_manager
    store.create_rubric({'title': 'Kept'}, 'owner@example.test', 1, creation=request(str(uuid.uuid4())))
    generate_once(db, request(str(uuid.uuid4()), op='rubric.generate'),
                  lambda: {'success': True, 'rubric': {'title': 'Draft'}})
    with closing(db.get_connection()) as conn, conn:
        conn.execute("UPDATE t_creation_requests SET expires_at=1 WHERE operation='rubric.generate'")
        conn.execute('UPDATE t_rubric_drafts SET expires_at=1')
    expire_creations(db)
    with closing(db.get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM t_creation_requests").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM t_rubric_drafts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM t_rubrics").fetchone()[0] == 1


def test_a_repeated_copy_survives_the_deletion_of_its_source(store, monkeypatch):
    from lamb.evaluaitor import rubric_service
    monkeypatch.setattr(rubric_service, 'RubricDatabaseManager', lambda: store)
    store.db_manager.get_user_organization_by_email = lambda email: {'id': 1}
    source = store.create_rubric({'title': 'One'}, 'owner@example.test', 1)
    store.get_rubric_by_id = store._get_rubric_by_id_unchecked = lambda key, *_: source
    copy = lambda creation: rubric_service.duplicate_rubric_logic('source', 'owner@example.test', 1, creation=creation)
    number = str(uuid.uuid4())
    first = copy(request(number, op='rubric.duplicate', content='source'))['rubric']
    store.get_rubric_by_id = store._get_rubric_by_id_unchecked = lambda key, *_: None
    again = copy(request(number, op='rubric.duplicate', content='source'))['rubric']
    assert again['rubric_id'] == first['rubric_id'] and again['title'] == 'One (Copy)'
    with pytest.raises(ValueError, match='not found'):
        copy(request(str(uuid.uuid4()), op='rubric.duplicate', content='source'))
    with pytest.raises(HTTPException) as other:
        copy(request(number, op='rubric.duplicate', content='another source'))
    assert other.value.status_code == 409


def test_missing_ids_are_the_same_when_a_request_is_repeated():
    from copy import deepcopy
    from lamb.evaluaitor.rubric_service import ensure_criterion_ids
    level = {'score': 1, 'label': 'Yes', 'description': 'Cited'}
    bare = {'name': 'Evidence', 'weight': 50, 'levels': [dict(level), dict(level)]}
    sent = [deepcopy(bare), deepcopy(bare)]
    first = ensure_criterion_ids(deepcopy(sent))
    assert ensure_criterion_ids(deepcopy(sent)) == first
    assert len({c['id'] for c in first}) == 2 and all(len({l['id'] for l in c['levels']}) == 2 for c in first)
    # A copy of a saved criterion, sent without its IDs, must not take the ID of the original.
    copied = ensure_criterion_ids([deepcopy(bare), deepcopy(first[0])])
    assert copied[1] == first[0] and copied[0]['id'] != first[0]['id']
