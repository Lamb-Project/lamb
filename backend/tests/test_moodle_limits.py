"""Limits and ownership are checked before Moodle or the Library do any work."""
import asyncio
import json
from unittest.mock import patch

import pytest

from lamb.moodle import destination, document_sources
from lamb.moodle.imports import store_for_runtime
from tests.moodle_library import FakeLibrary, shell_for
from tests.test_moodle_folders import folder, listed, reviewed
from tests.test_moodle_store import stores


def test_filter_before_materialization_but_limit_total_scanned(folder):
    rt, state, download = folder
    state['files'] = {f'/old/{i}.md': b'x' for i in range(600)}
    state['files'].update({'/unit/only.md': b'OK', '/unit/movie.mp3': b'no', '/unit/private.md': b'no'})
    ref = listed(rt)
    with patch('lamb.moodle.folders.digest', wraps=document_sources.digest) as hashes:
        _, approved = reviewed(rt, ref, '--path /unit/ --exclude /unit/private.md')
    assert hashes.call_count == 3 and len(download.calls) == 1
    assert {r['reason'] for r in approved['skipped']} == {'unsupported_format', 'excluded_by_user'}
    assert approved['file_count'] == 1
    state['files'].update({f'/other/{i}.md': b'x' for i in range(destination.MAX_INVENTORY)})
    with pytest.raises(ValueError, match='4096'):
        reviewed(rt, ref, '--path /unit/')
    assert len(download.calls) == 1


def test_bounded_courses_books_and_paths(folder):
    rt, state, download = folder
    ref = listed(rt)
    with pytest.raises(ValueError, match='64 levels'):
        reviewed(rt, ref, '--path /' + 'a/' * 80)
    with patch.object(document_sources.CourseService, 'call', return_value=[{}] * 4097), \
         patch.object(document_sources, 'CourseContent', side_effect=AssertionError):
        with pytest.raises(ValueError, match='sections'):
            document_sources.modules(None, 42)
    tree = []
    for _ in range(39):
        tree = [{'hidden': 1, 'subitems': tree}]
    with pytest.raises(ValueError, match='nesting'):
        document_sources.book_chapters({'contents': [
            {'type': 'content', 'filename': 'structure', 'content': json.dumps(tree)}]})
    assert not download.called


def test_someone_elses_library_is_refused_before_download(folder):
    rt, state, download = folder
    ref = listed(rt)
    own = {'organization_id': 1, 'owner_user_id': 7, 'status': 'active', 'name': 'X'}
    for entry in [None, dict(own, owner_user_id=8, is_shared=True), dict(own, organization_id=2)]:
        with patch.object(rt.store.db, 'get_library', return_value=entry):
            with pytest.raises(PermissionError, match='own'):
                reviewed(rt, ref)
    assert not download.called
    assert not list(store_for_runtime(rt).list('reviews'))


def test_batch_bytes_count_the_moodle_original_and_the_converted_text(folder, monkeypatch):
    rt, state, download = folder
    ref = listed(rt)
    command, approved = reviewed(rt, ref)
    reviews = len(list(store_for_runtime(rt).list('reviews')))
    http = FakeLibrary(rt.store.db)
    for small in ('source_bytes', 'bytes'):
        documents = [{'review': {'source_bytes': 9, 'bytes': 9, small: 2}}] * 2
        with pytest.raises(ValueError, match='together'):
            destination.check_batch(documents, 2, 10)
    monkeypatch.setattr('lamb.moodle.folders.MAX_BATCH_BYTES', 20)
    result = asyncio.run(shell_for(rt, http).execute(command, confirmed=True, review=approved))
    assert not result.success and not http.uploads
    with pytest.raises(ValueError):
        reviewed(rt, ref)
    assert len(list(store_for_runtime(rt).list('reviews'))) == reviews
