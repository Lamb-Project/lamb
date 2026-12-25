import asyncio
import json
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, unquote
import pytest
import respx
from httpx import Response
from tests.test_moodle_runtime import runtime
from tests.test_moodle_store import stores
from tests.test_moodle_scoped_reads import responses
from lamb.aac.liteshell.shell import prepare_command
from lamb.moodle.folders import MAX_BATCH_BYTES, clean_path
from tests.moodle_library import LIBRARY, FakeLibrary, add_library, shell_for


@pytest.fixture
def folder(stores, tmp_path):
    with respx.mock:
        rt = runtime(stores); rt.cache_root = tmp_path
        add_library(rt.store.db)
        _, read = responses()
        state = {'files': {'/same.md': b'ROOT_EVIDENCE', '/unit/same.md': b'NESTED_EVIDENCE',
                           '/unit/deep/lesson.html': b'<h1>DEEP_EVIDENCE</h1><img src="no">', '/unit/audio.mp3': b'audio'},
                 'hidden': False}
        def respond(request):
            fn = parse_qs(request.content.decode())['wsfunction'][0]
            if fn == 'core_course_get_contents':
                return Response(200, json=[{'id': 1, 'name': 'Section', 'modules': [{
                    'id': 22, 'instance': 32, 'contextid': 202, 'name': 'Readings', 'modname': 'folder',
                    'uservisible': not state['hidden'], 'contents': [
                        {'type': 'file', 'filename': path.rsplit('/', 1)[1], 'filepath': path.rsplit('/', 1)[0] + '/',
                         'fileurl': 'https://moodle.test/pluginfile.php/202/mod_folder/content/1' + path + '?forcedownload=1',
                         'filesize': len(content), 'timemodified': 1} for path, content in state['files'].items()]}]}])
            return read(request)
        respx.post('https://moodle.test/webservice/rest/server.php').mock(side_effect=respond)
        download = respx.post(re.compile(r'https://moodle.test/webservice/pluginfile.php/202/mod_folder/content/1/.*')).mock(
            side_effect=lambda r: Response(200, content=state['files'][unquote(r.url.path.split('/content/1')[1])]))
        yield rt, state, download


def listed(rt):
    return rt.execute('folder.list', {'course_id': 10})[0]['source_ref']


def reviewed(rt, ref, suffix=''):
    command = f'moodle import folder {ref} {suffix} --library {LIBRARY}'
    key, _, params, _ = prepare_command(command)
    return command, rt.prepare_import(key.removeprefix('moodle.'), params)


@respx.mock
def test_recursive_inventory_paths_exclusions_and_no_body_download(folder):
    rt, state, download = folder
    ref = listed(rt)
    inv = rt.execute('folder.inspect', {'source_ref': ref, 'path': '/', 'exclude': ()})
    assert inv['file_count'] == 3 and inv['ready']
    assert [f['path'] for f in inv['files']] == ['/same.md', '/unit/deep/lesson.html', '/unit/same.md']
    assert inv['skipped'][0]['reason'] == 'unsupported_format'
    assert not download.called and 'NESTED_EVIDENCE' not in json.dumps(inv) + json.dumps(rt.context)
    subset = rt.execute('folder.inspect', {'source_ref': ref, 'path': '/unit/', 'exclude': ('/unit/deep/',)})
    assert [f['path'] for f in subset['files']] == ['/unit/same.md']
    with pytest.raises(ValueError, match='not present'):
        rt.execute('folder.inspect', {'source_ref': ref, 'path': '/', 'exclude': ('/does-not-exist/',)})


@respx.mock
def test_one_review_imports_all_files_with_distinct_names_and_idempotent_finish(folder):
    rt, _, _ = folder
    command, review = reviewed(rt, listed(rt))
    assert review['file_count'] == 3 and 'ROOT_EVIDENCE' not in json.dumps(review)
    from lamb.moodle.import_review import render_review
    assert 'Archivos para importar: 3' in render_review(review, 'es')
    http = FakeLibrary(rt.store.db)
    shell = shell_for(rt, http)
    async def run():
        assert not (await shell.execute(command)).success
        assert not http.uploads
        imported = await shell.execute(command, confirmed=True, review=review)
        assert imported.success, imported.error
        assert imported.data['counts'] == {'completed': 3}
        assert http.titles == ['same.md', 'unit/deep/lesson.html', 'unit/same.md']
        assert [u['name'] for u in http.uploads] == ['same.md', 'lesson.md', 'same.md']
        assert {u['source_url'] for u in http.uploads} == {'https://moodle.test/mod/folder/view.php?id=22'}
        assert {u['plugin_name'] for u in http.uploads} == {'simple_import'}
        status = await shell.execute('moodle folder status ' + imported.data['batch_id'])
        assert status.data['status'] == 'completed' and len(http.uploads) == 3
        result = await shell.execute('moodle folder finish ' + imported.data['batch_id'])
        assert result.success, result.error
        repeated = await shell.execute(command, confirmed=True, review=review)
        assert repeated.data['batch_id'] == imported.data['batch_id'] and len(http.uploads) == 3
    asyncio.run(run())


@respx.mock
def test_importing_the_same_folder_again_keeps_one_copy(folder):
    rt, _, _ = folder
    http = FakeLibrary(rt.store.db)
    shell = shell_for(rt, http)
    for expected in (0, 3):
        command, review = reviewed(rt, listed(rt))
        result = asyncio.run(shell.execute(command, confirmed=True, review=review))
        assert result.success, result.error
        assert result.data['outcome'] == 'completed' and result.data['duplicate_count'] == expected
    assert len(http.items) == 3


@pytest.mark.parametrize('change', ['bytes', 'add', 'remove', 'hidden', 'session', 'course'])
@respx.mock
def test_changed_or_foreign_folder_review_never_starts_delivery(folder, change):
    rt, state, _ = folder
    command, review = reviewed(rt, listed(rt))
    if change == 'bytes': state['files']['/same.md'] = b'OTHER_EVIDENCE'
    if change == 'add': state['files']['/added.md'] = b'New'
    if change == 'remove': del state['files']['/same.md']
    if change == 'hidden': state['hidden'] = True
    if change == 'session': rt.context['document_scope'] = 'different-session'
    if change == 'course': rt.context['course_id'] = 99
    http = FakeLibrary(rt.store.db)
    result = asyncio.run(shell_for(rt, http).execute(command, confirmed=True, review=review))
    assert not result.success and not http.uploads


@pytest.mark.parametrize('arrived', [True, False])
@respx.mock
def test_a_lost_upload_reply_survives_a_restart_and_leaves_one_copy(folder, arrived):
    rt, _, _ = folder
    command, review = reviewed(rt, listed(rt))
    def lose(what, n):
        if n == 2: raise OSError('Connection lost')
    http = FakeLibrary(rt.store.db, **{'after' if arrived else 'before': lose})
    shell = shell_for(rt, http)
    async def run():
        result = await shell.execute(command, confirmed=True, review=review)
        assert result.success, result.error
        assert result.data['counts'] == {'completed': 2, 'interrupted': 1} and result.data['outcome'] == 'retryable'
        # Recreate runtime from the persisted document context, as after a restart.
        from lamb.moodle.runtime import MoodleRuntime
        restored = MoodleRuntime(rt.store, cipher=rt._cipher); restored.cache_root = rt.cache_root
        restored.context = json.loads(json.dumps(rt.context))
        shell.moodle = restored
        done = await shell.execute(result.data['next_command'])
        assert done.success, done.error
        assert done.data['outcome'] == 'completed' and len(http.uploads) == 4 and len(http.items) == 3
        assert done.data['duplicate_count'] == int(arrived)
    asyncio.run(run())


@respx.mock
def test_a_batch_sent_to_an_old_knowledge_base_can_only_be_read(folder):
    rt, _, _ = folder
    from lamb.moodle.imports import store_for_runtime
    command, review = reviewed(rt, listed(rt))
    storage = store_for_runtime(rt)
    ticket = storage.get('reviews', review['review_id'])
    old = {'single_file': False, 'kb_id': 12}
    ticket['review']['destination'], ticket['approved'] = old, True
    for row, key in zip(ticket['review']['files'], ticket['children']):
        child = storage.get('reviews', key)
        row['destination'] = child['review']['destination'] = old
        storage.put('reviews', key, child)
    storage.put('reviews', review['review_id'], ticket)
    http = FakeLibrary(rt.store.db)
    shell = shell_for(rt, http)
    for verb in ('status', 'finish'):
        result = asyncio.run(shell.execute(f"moodle folder {verb} {review['review_id']}"))
        assert result.success, result.error
        assert result.data['outcome'] == 'failed' and not result.data['can_continue'] and '--library' in result.data['note']
    refused = asyncio.run(shell.execute('moodle folder retry ' + review['review_id']))
    assert not refused.success and '--library' in refused.error and not http.uploads


@respx.mock
def test_folder_bounds_precede_download(folder):
    rt, state, download = folder
    state['files'] = {f'/{i}.md': b'X' for i in range(21)}
    ref = listed(rt)
    with pytest.raises(ValueError, match='1-20'): reviewed(rt, ref)
    assert not download.called
    state['files'] = {f'/{i}.md': b'X' for i in range(101)}
    with pytest.raises(ValueError, match='100'): reviewed(rt, ref)
    assert not download.called


@pytest.mark.parametrize('path', ['../x', '/a/../b', '/a\\b', '/a\nb'])
def test_folder_path_validation(path):
    with pytest.raises(ValueError): clean_path(path)


def test_folder_contract_rejects_single_file_and_requires_destination():
    for command in ('moodle import folder ref --single-file', 'moodle import folder ref', 'moodle import folder ref --library'):
        with pytest.raises(ValueError): prepare_command(command)


@respx.mock
def test_folder_download_preserves_encoded_names_and_strips_only_presentation_hint():
    from lamb.moodle.documents import download_file
    endpoint = 'https://moodle.test/webservice/pluginfile.php/202/mod_folder/content/1/Unit%201/notes%23one.md'
    route = respx.post(endpoint).mock(return_value=Response(200, content=b'Text'))
    item = {'filename':'notes#one.md','url':endpoint+'?forcedownload=1'}
    assert download_file('https://moodle.test','secret',item).content == b'Text'
    assert not route.calls.last.request.url.query
    assert parse_qs(route.calls.last.request.content.decode()) == {'token':['secret']}
    for query in ('token=secret', 'forcedownload=1&token=secret', 'forcedownload=2', 'forcedownload=1&forcedownload=0'):
        with pytest.raises(PermissionError):
            download_file('https://moodle.test','secret',dict(item,url=endpoint+'?'+query))


@pytest.mark.parametrize('completed', [True, False])
def test_aac_does_not_request_another_approval_for_a_completed_batch(completed):
    from tests.test_aac_legacy import agent, tool
    from lamb.aac.liteshell.shell import ShellResult
    a, _, shell = agent([])
    shell.execute.return_value = ShellResult(True, data={'batch_id':'batch', 'status':'completed' if completed else 'partial'})
    result = asyncio.run(a._execute_tool(tool('moodle folder finish batch')))
    shell.execute.assert_awaited_once()
    assert shell.execute.await_args.args[0] == 'moodle folder finish batch'
    assert not a.pending_action
    assert result['data']['status'] == ('completed' if completed else 'partial')
