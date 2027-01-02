import asyncio
import io
import json
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs
import pytest
import respx
from httpx import Response
from tests.test_moodle_runtime import runtime
from tests.test_moodle_store import stores
from tests.test_moodle_scoped_reads import responses
from lamb.aac.liteshell.shell import prepare_command
from lamb.moodle.documents import download_file, validate_archive
from lamb.moodle.html_document import convert_html
from lamb.moodle.imports import store_for_runtime
from tests.moodle_library import LIBRARY, FakeLibrary, add_library, shell_for


def test_import_destinations_and_confirmation_policy():
    from lamb.aac.authorization import ActionAuthorizer
    for kind in ('file', 'page', 'book'):
        key, _, p, _ = prepare_command(f'moodle import {kind} ref --library {LIBRARY}')
        assert p['library'] == LIBRARY and ActionAuthorizer().check(key) == 'ask'
        for suffix in ('', '--library', '--to kb 1', '--single-file', '12', '--new-library X'):
            with pytest.raises(ValueError): prepare_command('moodle import ' + kind + ' ref ' + suffix)


@pytest.fixture
def source(stores, tmp_path):
    rt = runtime(stores); rt.cache_root = tmp_path
    add_library(rt.store.db)
    _, read = responses()
    state = {'content': b'Evidence', 'mtime': 1, 'present': True}
    def respond(request):
        p = parse_qs(request.content.decode()); fn = p['wsfunction'][0]
        if fn == 'core_course_get_contents':
            return Response(200, json=[{'id': 1, 'name': 'Section', 'modules': [
                {'id': 21, 'instance': 31, 'modname': 'resource', 'contextid': 201, 'name': 'Lesson',
                 'contents': [{'type': 'file', 'filename': 'lesson.txt', 'filesize': len(state['content']),
                               'fileurl': 'https://moodle.test/pluginfile.php/201/mod_resource/content/0/lesson.txt'}]},
                {'id': 22, 'instance': 32, 'modname': 'page', 'contextid': 202, 'name': 'Guide', 'contents': [{'filename':'index.html', 'filepath':'/', 'fileurl':'https://moodle.test/pluginfile.php/202/mod_page/content/index.html', 'filesize':0}]}]}])
        if fn == 'core_files_get_files':
            return Response(200, json={'files': [{'filename': 'lesson.txt',
                'url': 'https://moodle.test/pluginfile.php/201/mod_resource/content/0/lesson.txt',
                'filesize': len(state['content']), 'timemodified': state['mtime'], 'isdir': False}] if state['present'] else []})
        if fn == 'mod_page_get_pages_by_courses':
            return Response(200, json={'pages': [{'id': 32, 'course': 10, 'name': 'Guide',
                'timemodified': state['mtime'], 'content': state['content'].decode()}]})
        return read(request)
    respx.post('https://moodle.test/webservice/rest/server.php').mock(side_effect=respond)
    fetched = respx.post('https://moodle.test/webservice/pluginfile.php/201/mod_resource/content/0/lesson.txt').mock(
        side_effect=lambda request: Response(200, content=state['content'], headers={'content-type': 'text/plain'}))
    respx.post('https://moodle.test/webservice/pluginfile.php/202/mod_page/content/index.html').mock(
        side_effect=lambda request: Response(200, content=state['content'], headers={'content-type': 'text/html'}))
    return rt, state, fetched


def review(rt, command):
    key, _, params, _ = prepare_command(command)
    return rt.prepare_import(key.removeprefix('moodle.'), params)


def listed_file(shell):
    async def run():
        await shell.execute('moodle course get 10')
        found = await shell.execute('moodle file list 201 --component mod_resource --filearea content')
        assert found.success, found.error
        return f"moodle import file {found.data[0]['file_id']} --library {LIBRARY}"
    return asyncio.run(run())


@respx.mock
def test_one_resource_creates_library_and_imports_only_after_approval(source):
    rt, _, _ = source
    http = FakeLibrary(rt.store.db)
    shell = shell_for(rt, http)
    assert asyncio.run(shell.execute("moodle course inventory 10")).success
    command = 'moodle import course 10 --module 21 --new-library "Mis apuntes"'
    approval = review(rt, command)
    assert approval['destination']['new_library'] == 'Mis apuntes'
    assert [row['path'] for row in approval['files']] == ['Lesson/lesson.txt']
    assert not asyncio.run(shell.execute(command)).success
    assert not http.created and not http.uploads
    for _ in range(2):
        result = asyncio.run(shell.execute(command, confirmed=True, review=approval))
        assert result.success, result.error
        assert result.data['status'] == 'completed'
    assert http.created == [{'name': 'Mis apuntes', 'description': ''}]
    assert {library for library, _ in http.items} == {result.data['library_id']}
    assert result.data['library_id'] != LIBRARY
    assert [row['source_url'] for row in http.uploads] == ['https://moodle.test/mod/resource/view.php?id=21']


@respx.mock
def test_import_review_scope_revalidation_upload_and_no_duplicate(source):
    rt, state, fetched = source
    http = FakeLibrary(rt.store.db)
    shell = shell_for(rt, http)
    command = listed_file(shell)
    async def run():
        assert not (await shell.execute(command, confirmed=True)).success
        approval = review(rt, command)
        assert approval['bytes'] == approval['source_bytes'] == 8
        assert approval['destination'] == {'library_id': LIBRARY, 'name': 'Course readings'}
        rt.context['document_scope'] += '-other'
        assert not (await shell.execute(command, confirmed=True, review=approval)).success
        rt.context['document_scope'] = rt.context['document_scope'].removesuffix('-other')
        result = await shell.execute(command, confirmed=True, review=approval)
        assert result.success, result.error
        assert http.uploads == [{'name': 'lesson.txt', 'bytes': b'Evidence', 'plugin_name': 'simple_import', 'title': 'lesson.txt',
                                 'source_url': 'https://moodle.test/mod/resource/view.php?id=21'}]
        item, = http.items.values()
        assert result.data['outcome'] == 'completed' and result.data['result']['item_id'] == item
        assert f'kb add KB_ID {LIBRARY} {item}' in result.data['next_step']
        saved = store_for_runtime(rt).get('receipts', result.data['import_id'])
        assert 'content' not in saved and saved['source']['module_id'] == 21
        repeated = await shell.execute(command, confirmed=True, review=approval)
        assert repeated.success and repeated.data['import_id'] == result.data['import_id']
        assert len(http.uploads) == 1
        state['content'] = b'Changed!'
        rejected = await shell.execute(command, confirmed=True, review=approval)
        assert not rejected.success and 'changed' in rejected.error
    asyncio.run(run())
    assert fetched.calls and all(not call.request.url.query for call in fetched.calls)
    assert parse_qs(fetched.calls[0].request.content.decode())['token'] == ['fixture']


@respx.mock
def test_a_refresh_adds_the_new_version_and_names_who_uses_the_earlier_one(source):
    rt, state, _ = source
    http = FakeLibrary(rt.store.db)
    shell = shell_for(rt, http)
    command = listed_file(shell)
    first = asyncio.run(shell.execute(command, confirmed=True, review=review(rt, command)))
    assert first.success, first.error
    refresh = 'moodle import refresh ' + first.data['import_id']
    same = asyncio.run(shell.execute(refresh, confirmed=True, review=review(rt, refresh)))
    assert same.data['result']['already_present'] and 'earlier_document' not in same.data['result']
    state['content'] = b'Second edition'
    approval = review(rt, refresh)
    from lamb.moodle.import_review import render_review
    assert 'The earlier document stays' in render_review(approval, 'en')
    second = asyncio.run(shell.execute(refresh, confirmed=True, review=approval))
    assert second.success, second.error
    earlier = second.data['result']['earlier_document']
    assert earlier['item_id'] == first.data['result']['item_id'] != second.data['result']['item_id']
    assert earlier['knowledge_bases'] == ['Forest course'] and earlier['others'] == 1
    listed = asyncio.run(shell.execute('moodle import list'))
    assert {row['import_id'] for row in listed.data} == {first.data['import_id'], same.data['import_id'], second.data['import_id']}


@respx.mock
def test_a_teacher_who_loses_the_role_keeps_what_was_imported(source, monkeypatch):
    """#660. LAMB stops reading the course at once, also with an approval given before. The Library does not change."""
    from lamb.moodle import scope
    rt, state, fetched = source
    http = FakeLibrary(rt.store.db)
    shell = shell_for(rt, http)
    command = listed_file(shell)
    first = asyncio.run(shell.execute(command, confirmed=True, review=review(rt, command)))
    assert first.success, first.error
    refresh = 'moodle import refresh ' + first.data['import_id']
    state['content'] = b'Second edition'
    approval = review(rt, refresh)
    library, items, reads = dict(rt.store.db.libraries), dict(http.items), len(fetched.calls)

    monkeypatch.setattr(scope.CourseIdentityService, 'own_course_profile',
                        lambda self, course, owner: {'id': 7, 'roles': [{'shortname': 'student'}]})
    assert not asyncio.run(shell.execute(refresh, confirmed=True, review=approval)).success
    for again in (refresh, command):
        with pytest.raises(PermissionError):
            review(rt, again)
    assert not asyncio.run(shell.execute('moodle file list 201 --component mod_resource --filearea content')).success
    assert len(fetched.calls) == reads and len(http.uploads) == 1
    assert rt.store.db.libraries == library and http.items == items
    # The list of imports describes the course, so it needs the role. The document is still in the Library.
    assert asyncio.run(shell.execute('moodle import list')).data == []


@pytest.mark.parametrize('destination', [{'single_file': False, 'kb_id': 12}, {'single_file': True, 'kb_id': None}])
@respx.mock
def test_imports_made_before_the_library_stay_readable(source, destination):
    rt, _, _ = source
    http = FakeLibrary(rt.store.db)
    shell = shell_for(rt, http)
    command = listed_file(shell)
    result = asyncio.run(shell.execute(command, confirmed=True, review=review(rt, command)))
    storage = store_for_runtime(rt)
    identity = result.data['import_id']
    for state, outcome in (('completed', 'completed'), ('processing', 'failed'), ('outcome_unknown', 'failed')):
        storage.put('receipts', identity, dict(storage.get('receipts', identity), status=state, destination=destination,
                                               result={'file_registry_id': 4}))
        for verb in ('status', 'finish'):
            shown = asyncio.run(shell.execute(f'moodle import {verb} {identity}'))
            assert shown.success, shown.error
            assert shown.data['outcome'] == outcome and '--library' in shown.data['note'] and not shown.data['can_continue']
        assert asyncio.run(shell.execute('moodle import list')).data[0]['import_id'] == identity
        assert asyncio.run(shell.execute('moodle import check ' + identity)).success
        with pytest.raises(ValueError, match='--library'):
            review(rt, 'moodle import refresh ' + identity)


@pytest.mark.parametrize('change', [{'owner': 8}, {'organization': 2}, {'status': 'provisional'}])
@respx.mock
def test_only_an_own_library_receives_documents(source, change):
    rt, _, fetched = source
    http = FakeLibrary(rt.store.db)
    shell = shell_for(rt, http)
    command = listed_file(shell)
    approval = review(rt, command)
    before = len(fetched.calls)
    add_library(rt.store.db, **change)
    with pytest.raises(PermissionError, match='Library you own'):
        review(rt, command)
    assert len(fetched.calls) == before
    assert not asyncio.run(shell.execute(command, confirmed=True, review=approval)).success and not http.uploads


@respx.mock
def test_page_bodies_never_returned_and_large_review(source):
    rt, state, _ = source
    state['content'] = b'<h1>Untrusted</h1><p>INJECTION_DO_NOT_EXPOSE</p>'
    rows = rt.execute('page.list', {'course_id': 10})
    assert 'INJECTION_DO_NOT_EXPOSE' not in json.dumps(rows)
    assert 'INJECTION_DO_NOT_EXPOSE' not in json.dumps(rt.context)
    command = f"moodle import page {rows[0]['source_ref']} --library {LIBRARY}"
    approval = review(rt, command)
    assert 'INJECTION_DO_NOT_EXPOSE' not in json.dumps(approval)
    # The legacy activity listing is metadata-only too.
    rows = rt.execute('content.list', {'course_id': 10, 'module_type': 'page'})
    assert 'large large' not in json.dumps(rows)


@respx.mock
def test_changed_source_and_foreign_session_fail_before_delivery(source):
    rt, state, _ = source
    rows = rt.execute('page.list', {'course_id': 10})
    command = f"moodle import page {rows[0]['source_ref']} --library {LIBRARY}"
    approval = review(rt, command)
    state['content'] = b'changed with same timestamp'
    key, _, params, _ = prepare_command(command)
    with pytest.raises(PermissionError, match='changed'):
        rt.execute('import.page', params, confirmed=True, review=approval)
    rt.context = {'generation': rt.snapshot()['generation'], 'course_id': 10}
    with pytest.raises(PermissionError): review(rt, command)
    with pytest.raises(PermissionError): rt.execute('page.list', {'course_id': 999})


@respx.mock
def test_download_rejects_urls_redirects_oversize_and_unsupported_formats():
    item = {'filename': 'lesson.txt', 'url': 'https://other.test/pluginfile.php/1/file', 'filesize': 1}
    with pytest.raises(PermissionError): download_file('https://moodle.test', 'secret-token', item, text_only=True)
    assert not respx.calls
    item['url'] = 'https://moodle.test/pluginfile.php/1/file'
    route = respx.post('https://moodle.test/webservice/pluginfile.php/1/file').mock(return_value=Response(302, headers={'location': 'https://other.test'}))
    with pytest.raises(ValueError) as exc: download_file('https://moodle.test', 'secret-token', item, text_only=True)
    assert 'secret-token' not in str(exc.value)
    for ext in ('zip', 'xml', 'wav', 'mp3'):
        item['filename'] = 'lesson.' + ext
        with pytest.raises(ValueError): download_file('https://moodle.test', 'secret-token', item)
    item.update(filename='lesson.txt', filesize=11 * 1024 * 1024)
    with pytest.raises(ValueError): download_file('https://moodle.test', 'secret-token', item, text_only=True)
    assert len(route.calls) == 1


def test_archive_expansion_is_bounded():
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('huge.xml', b' ' * (51 * 1024 * 1024))
    with pytest.raises(ValueError, match='Expanded'): validate_archive(archive.getvalue(), '.docx')


def test_html_conversion_and_losses():
    html = '<h1>Title</h1><ul><li>One</li><li>Two</li></ul><a href="/guide?id=2&token=SECRET">Guide</a><table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table><img src="https://evil.test"><script>BAD</script><iframe>BAD</iframe><table><tr><td colspan="2">Wide</td></tr></table>'
    text, losses = convert_html(html, 'https://moodle.test/mod/page/view.php?id=1')
    assert '# Title' in text and '- One' in text and '- Two' in text
    assert '[Guide](https://moodle.test/guide?id=2)' in text
    assert '| A | B |\n| --- | --- |\n| 1 | 2 |' in text
    assert 'SECRET' not in text and 'BAD' not in text and 'evil.test' not in text
    assert losses == {'images': 1, 'media': 1, 'complex_tables': 1, 'active_content': 1, 'formatting': 0, 'authenticated_links': 0, 'malformed_html': 0}


def test_book_hidden_chapters_are_not_downloaded():
    from lamb.moodle.document_sources import book_chapters
    module = {'contents': [{'type': 'content', 'filename': 'structure', 'content': json.dumps([
        {'title': 'First', 'href': '1/index.html', 'hidden': 0},
        {'title': 'Hidden', 'href': '2/index.html', 'hidden': 1, 'subitems': [{'title': 'Child', 'href': '3/index.html'}]},
        {'title': 'Last', 'href': '4/index.html', 'hidden': 0}])},
        *[{'filename': 'index.html', 'filepath': f'/{n}/', 'fileurl': f'https://moodle.test/pluginfile.php/{n}'} for n in (1, 4)]]}
    chapters, hidden = book_chapters(module)
    assert [x['chapter_id'] for x in chapters] == [1, 4] and hidden == 2


@respx.mock
def test_document_http_sessions_are_owner_scoped_and_confirm_handles_are_required(source, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from lamb.moodle.router import router, store_for
    from lamb.auth_context import get_auth_context
    from lamb.moodle.runtime import MoodleRuntime
    rt, state, _ = source
    app = FastAPI(); app.include_router(router)
    auth = SimpleNamespace(user={'id': 7, 'email': 'fixture@test'}, organization={'id': 1})
    app.dependency_overrides[get_auth_context] = lambda: auth
    app.dependency_overrides[store_for] = lambda: rt.store
    monkeypatch.setattr('lamb.moodle.runtime.TokenCipher', lambda: rt._cipher)
    # Match the endpoint's default storage with this fixture runtime.
    monkeypatch.setattr('lamb.moodle.import_store.private_root', lambda: rt.cache_root)
    c = TestClient(app)
    first = c.post('/moodle/documents/sessions').json()['session']
    second = c.post('/moodle/documents/sessions').json()['session']
    listed = c.post('/moodle/documents/commands', json={'session': first, 'command': 'moodle page list 10'})
    assert listed.status_code == 200, listed.text
    ref = listed.json()[0]['source_ref']
    command = f'moodle import page {ref} --library {LIBRARY}'
    review_response = c.post('/moodle/documents/commands', json={'session': first, 'command': command})
    assert review_response.status_code == 200, review_response.text
    review_id = review_response.json()['review']['review_id']
    denied = c.post('/moodle/documents/commands', json={'session': second, 'command': command, 'confirm': review_id})
    assert denied.status_code == 400 and 'another session' in denied.text
    denied = c.post('/moodle/documents/commands', json={'session': '../foreign', 'command': 'moodle page list 10'})
    assert denied.status_code == 403
    denied = c.post('/moodle/documents/commands', json={'session': first, 'command': 'moodle forum post 1'})
    assert denied.status_code == 400
    app.dependency_overrides.clear()
    assert c.post('/moodle/documents/sessions').status_code in {401, 403}


def test_aac_approval_forwards_persisted_import_review():
    from tests.test_aac_legacy import agent, message
    from lamb.aac.liteshell.shell import ShellResult
    a, _, shell = agent([message('Imported')])
    review = {'review_id': 'opaque', 'characters': 42}
    command = f'moodle import page md_fixture --library {LIBRARY}'
    a.pending_action = {'action_key': 'moodle.import.page', 'command': command, 'moodle_review': review}
    shell.execute.return_value = ShellResult(True, data={'status': 'completed'})
    asyncio.run(a._resolve_pending_action('yes'))
    shell.execute.assert_awaited_once_with(command, confirmed=True, review=review)


def test_import_review_is_localized_and_does_not_dump_internal_hashes():
    from lamb.moodle.import_review import LABELS, render_review
    review = {'source': {'title': 'Guide', 'source_url': 'https://moodle.test/mod/page/view.php?id=1', 'course_id': 1, 'module_id': 2},
              'destination': {'library_id': LIBRARY, 'name': 'Bosque'}, 'source_hash': 'INTERNAL_HASH', 'bytes': 200000}
    text = render_review(review, 'es')
    assert 'Fuente: Guide' in text and 'Destino: Biblioteca Bosque' in text and 'Ninguna base de conocimiento' in text
    assert 'INTERNAL_HASH' not in text
    assert len({frozenset(words) for words in LABELS.values()}) == 1 and set(LABELS) == {'en', 'es', 'ca', 'eu'}


def test_citation_of_an_older_single_file_is_hash_bound_and_optional(tmp_path, monkeypatch):
    from lamb.document_provenance import single_provenance
    from lamb.moodle.document_sources import digest
    monkeypatch.setattr('lamb.document_provenance.private_root', lambda: tmp_path)
    path = tmp_path / 'import-citations' / (digest('7/owned.md') + '.json')
    path.parent.mkdir()
    path.write_text(json.dumps({'reference': '7/owned.md', 'converted_hash': digest(b'Evidence'),
                                'source': {'title': 'Guide', 'source_url': 'https://moodle.test/mod/page/view.php?id=2'}}))
    assert single_provenance('7/owned.md', 'Evidence')['title'] == 'Guide'
    assert single_provenance('8/owned.md', 'Evidence') == {}
    assert single_provenance('7/owned.md', 'Changed') == {}
    path.write_text('broken')
    assert single_provenance('7/owned.md', 'Evidence') == {}


@respx.mock
def test_cheap_page_check_avoids_body_endpoint(source):
    rt, state, _ = source
    rows = rt.execute('page.list', {'course_id': 10})
    command = f"moodle import page {rows[0]['source_ref']} --library {LIBRARY}"
    approval = review(rt, command)
    storage = store_for_runtime(rt)
    data = storage.get('reviews', approval['review_id'])
    import uuid
    identity = str(uuid.uuid4())
    data.update(import_id=identity, status='completed')
    storage.put('receipts', identity, data)
    respx.calls.clear()
    checked = rt.execute('import.check', {'import_id': identity, 'verify_content': False})
    assert checked['content_hash_checked'] is False
    # This minimal fixture lacks an exported timestamp: report unknown, not unchanged.
    assert checked['metadata_changed'] is None
    assert all(parse_qs(c.request.content.decode()).get('wsfunction') != ['mod_page_get_pages_by_courses'] for c in respx.calls)


@pytest.mark.parametrize('html', ['<img src="image.png">', '<script>Only code</script>', '<iframe>Only embed</iframe>'])
def test_media_only_document_cannot_masquerade_as_text(html):
    with pytest.raises(ValueError, match='no importable text'):
        convert_html(html, 'https://moodle.test')
