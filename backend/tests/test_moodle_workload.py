"""Moodle preflight exercises the same command, review and delivery paths as AAC and CLI."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import respx

from lamb.aac.liteshell.shell import LiteShell, prepare_command
from lamb.moodle import document_sources, workload
from lamb.moodle.documents import Download
from lamb.moodle.import_review import render_review
from lamb.moodle.imports import store_for_runtime
from lamb.moodle.ingestion import configuration
from tests.test_moodle_folders import folder, listed, reviewed
from tests.test_moodle_import import source, review
from tests.test_moodle_store import stores


@pytest.mark.parametrize('kind,low,high', [
    ('RecursiveCharacterTextSplitter', 256, 8192), ('CharacterTextSplitter', 256, 8192),
    ('TokenTextSplitter', 128, 4096)])
def test_chunk_and_overlap_endpoints(kind, low, high):
    for size, overlap in [(1,0), (low - 1,0), (high + 1,0), (high,high//2+1), (10**12,0)]:
        with pytest.raises(ValueError):
            configuration(dict(chunk_size=size, chunk_overlap=overlap, splitter_type=kind))
    for size in (low, high):
        options = dict(chunk_size=size, chunk_overlap=size//2, splitter_type=kind)
        assert configuration(options)['chunk_overlap'] == size//2


def test_measure_real_splitters_offline_without_guessing_tokens():
    text = 'Algebra and geometry. Primer exercici. Explica la teva resposta.\n\n' * 15887
    doc = Download('reading.txt', text.encode(), 'text/plain')
    chars = workload.measure(doc, {})
    tokens = workload.measure(doc, {'splitter_type':'TokenTextSplitter'})
    assert (chars['passages'], tokens['passages']) == (1135, 353)
    assert chars['converted_bytes'] == tokens['converted_bytes'] == len(doc.content)
    assert tokens['embedding_bytes'] > len(doc.content)
    with pytest.raises(ValueError, match='paragraph'):
        workload.measure(Download('a.txt', b'X'*1001, 'text/plain'), {'splitter_type':'CharacterTextSplitter'})


def test_conversion_expansion_limits_and_unavailable_worker(monkeypatch):
    sheet = Download('sheet.csv', b'Name,Score\nA,0\nB,1\n', 'text/csv')
    result = workload.measure(sheet, {})
    assert result['converted_bytes'] > len(sheet.content)
    with monkeypatch.context() as m:
        m.setattr(workload, 'MAX_BYTES', len(sheet.content))
        with pytest.raises(ValueError, match='Converted document'):
            workload.measure(sheet, {})
    with patch('lamb.moodle.workload.subprocess.run', side_effect=OSError('private content')):
        with pytest.raises(ValueError, match='processing limits') as error:
            workload.measure(sheet, {})
        assert 'private content' not in str(error.value)


def test_converted_total_and_overlap_total_are_independent_limits(monkeypatch):
    doc = {'review':{'bytes':5,'workload':dict(source_bytes=4, jobs=1, passages=2, converted_bytes=8, embedding_bytes=14)}}
    assert workload.check_batch([doc,doc], 2, 16)['jobs'] == 2
    with pytest.raises(ValueError, match='Converted'):
        workload.check_batch([doc,doc], 2, 15)
    with pytest.raises(ValueError, match='documents'):
        workload.check_batch([doc,doc], 1, 16)
    monkeypatch.setattr(workload, 'MAX_EMBEDDING_BYTES', 27)
    with pytest.raises(ValueError, match='embedding bytes'):
        workload.check_batch([doc,doc], 2, 16)


def test_filter_before_materialization_but_limit_total_scanned(folder):
    rt, state, download = folder
    state['files'] = {f'/old/{i}.md': b'x' for i in range(600)}
    state['files'].update({'/unit/only.md': b'OK', '/unit/movie.mp3': b'no', '/unit/private.md': b'no'})
    ref = listed(rt)
    with patch('lamb.moodle.folders.digest', wraps=document_sources.digest) as hashes:
        _, approved = reviewed(rt, ref, '--path /unit/ --exclude /unit/private.md')
    assert hashes.call_count == 3 and len(download.calls) == 1
    assert {r['reason'] for r in approved['skipped']} == {'unsupported_format','excluded_by_user'}
    assert approved['workload']['jobs'] == approved['workload']['passages'] == 1
    state['files'].update({f'/other/{i}.md':b'x' for i in range(workload.MAX_INVENTORY)})
    with pytest.raises(ValueError, match='4096'):
        reviewed(rt, ref, '--path /unit/')
    assert len(download.calls) == 1


def test_bounded_courses_books_and_paths(folder):
    rt, state, download = folder
    ref = listed(rt)
    with pytest.raises(ValueError, match='64 levels'):
        reviewed(rt, ref, '--path /'+'a/'*80)
    with patch.object(document_sources.CourseService, 'call', return_value=[{}]*4097), \
         patch.object(document_sources, 'CourseContent', side_effect=AssertionError):
        with pytest.raises(ValueError, match='sections'):
            document_sources.modules(None, 42)
    tree = []
    for _ in range(39):
        tree = [{'hidden':1,'subitems':tree}]
    with pytest.raises(ValueError, match='nesting'):
        document_sources.book_chapters({'contents':[
            {'type':'content','filename':'structure','content':json.dumps(tree)}]})
    assert not download.called


def test_read_only_other_org_and_missing_destination_before_download(folder):
    rt, state, download = folder
    ref = listed(rt)
    for entry in [None, {'organization_id':1,'owner_user_id':8,'is_shared':True},
                  {'organization_id':2,'owner_user_id':7}]:
        with patch.object(rt.store.db, 'get_kb_registry_entry', return_value=entry):
            with pytest.raises(PermissionError, match='own'):
                reviewed(rt, ref)
    assert not download.called
    assert not list(store_for_runtime(rt).list('reviews'))


def test_fresh_approval_cannot_bypass_limits_or_create_destination(folder, monkeypatch):
    rt, state, download = folder
    command = f'moodle import folder {listed(rt)} --new-kb "Teacher readings"'
    approved = review(rt, command)
    assert approved['workload']['passages'] == 3
    for language, word in [('en','Passages'),('ca','Fragments'),('es','Fragmentos'),('eu','Zatiak')]:
        assert word+' 3' in render_review(approved, language)
    monkeypatch.setattr(workload,'MAX_PASSAGES',2)
    http = SimpleNamespace(post=AsyncMock(),get=AsyncMock())
    shell = LiteShell('', '', 'fixture', 1, user_id=7, moodle=rt)
    shell._http_client = http
    result = asyncio.run(shell.execute(command, confirmed=True, review=approved))
    assert not result.success and 'passages' in result.error
    http.post.assert_not_awaited()
    assert not list(store_for_runtime(rt).list('receipts'))
    before = len(list(store_for_runtime(rt).list('reviews')))
    with pytest.raises(ValueError, match='passages'):
        review(rt, command)
    assert len(list(store_for_runtime(rt).list('reviews'))) == before


@respx.mock
def test_refresh_validates_inherited_limit_and_ownership_before_fetch(source, monkeypatch):
    rt, state, fetched = source
    rt.execute('course.get', {'course_id':10})
    ref = rt.execute('file.list', {'contextid':201,'component':'mod_resource','filearea':'content'})[0]['file_id']
    command = f'moodle import file {ref} --to kb 12 --chunk-size 280 --chunk-overlap 100'
    approval = review(rt, command)
    http = SimpleNamespace(post=AsyncMock(return_value={'status':'success','file_registry_id':44}),
                           get=AsyncMock(return_value={'status':'completed'}))
    shell = LiteShell('', '', 'fixture', 1, user_id=7, moodle=rt)
    shell._http_client = http
    result = asyncio.run(shell.execute(command, confirmed=True, review=approval))
    assert result.success, result.error
    assert json.loads(http.post.await_args.kwargs['data']['moodle_workload']) == approval['workload']
    refresh = 'moodle import refresh ' + result.data['import_id']
    previous = len(fetched.calls)
    with patch.object(rt.store.db,'get_kb_registry_entry',return_value=None):
        with pytest.raises(PermissionError, match='own'):
            review(rt, refresh)
    with pytest.raises(ValueError, match='chunk-size'):
        review(rt, refresh+' --chunk-size 80000')
    assert previous == len(fetched.calls)
    state['content'] = b'valid ' * 150
    monkeypatch.setattr(workload,'MAX_PASSAGES',2)
    with pytest.raises(ValueError, match='passages'):
        review(rt, refresh)
    assert http.post.await_count == 1
