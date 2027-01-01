"""One approval creates a Library and imports a Moodle folder into it."""
import asyncio

import pytest

from lamb.aac.liteshell.http_client import APIResponseError
from lamb.aac.liteshell.shell import prepare_command
from lamb.moodle.import_review import render_review
from tests.moodle_library import FakeLibrary, add_library, shell_for
from tests.test_moodle_folders import folder, listed
from tests.test_moodle_store import stores


def prepare(rt):
    command = f'moodle import folder {listed(rt)} --new-library "Teacher readings" --description "For teachers"'
    key, _, params, _ = prepare_command(command)
    return command, rt.prepare_import(key.removeprefix('moodle.'), params)


def test_one_approval_creates_the_library_and_imports_once(folder):
    rt, _, _ = folder
    command, review = prepare(rt)
    assert 'Biblioteca Teacher readings' in render_review(review, 'ca')
    http = FakeLibrary(rt.store.db)
    shell = shell_for(rt, http)

    async def run():
        assert not (await shell.execute(command)).success
        assert not http.created and not http.uploads
        result = await shell.execute(command, confirmed=True, review=review)
        assert result.success, result.error
        data = result.data
        assert data['status'] == 'completed' and data['library_creation']['status'] == 'completed'
        assert http.created == [{'name': 'Teacher readings', 'description': 'For teachers'}]
        assert data['library_id'] == data['destination']['library_id'] in rt.store.db.libraries
        assert sorted(data['next_step'].split()[-3:]) == sorted(http.items.values()) and data['library_id'] in data['next_step']
        again = await shell.execute(command, confirmed=True, review=review)
        finished = await shell.execute('moodle folder finish ' + data['batch_id'])
        assert again.success and finished.success
        assert len(http.created) == 1 and len(http.uploads) == 3
    asyncio.run(run())


@pytest.mark.parametrize('arrived', [True, False])
def test_a_lost_reply_to_the_creation_never_makes_two_libraries(folder, arrived):
    rt, _, _ = folder
    command, review = prepare(rt)

    def lose(what, n):
        if what == 'create' and n == 1:
            raise TimeoutError('Reply lost')
    http = FakeLibrary(rt.store.db, **{'after' if arrived else 'before': lose})
    shell = shell_for(rt, http)
    first = asyncio.run(shell.execute(command, confirmed=True, review=review))
    assert first.success, first.error
    assert first.data['outcome'] == 'retryable' and first.data['library_creation']['status'] == 'not_confirmed'
    assert not http.uploads
    done = asyncio.run(shell.execute(first.data['next_command']))
    assert done.success, done.error
    assert done.data['outcome'] == 'completed' and len(http.uploads) == 3
    assert [row['name'] for row in rt.store.db.libraries.values()].count('Teacher readings') == 1


def test_a_refused_library_imports_nothing_and_says_why(folder):
    rt, _, _ = folder
    command, review = prepare(rt)
    add_library(rt.store.db, '22222222-2222-4222-8222-222222222222', 'Teacher readings', owner=8)
    http = FakeLibrary(rt.store.db)
    result = asyncio.run(shell_for(rt, http).execute(command, confirmed=True, review=review))
    assert result.success and result.data['outcome'] == 'failed' and not result.data['can_continue']
    assert 'another name' in result.data['library_creation']['note'] and not http.uploads


def test_a_name_the_teacher_already_uses_is_refused_before_approval(folder):
    rt, _, download = folder
    add_library(rt.store.db, name='Teacher readings')
    with pytest.raises(ValueError, match='already have'):
        prepare(rt)
    assert not download.called


def test_changed_source_does_not_even_create_the_library(folder):
    rt, state, _ = folder
    command, review = prepare(rt)
    state['files']['/new.md'] = b'NEW'
    http = FakeLibrary(rt.store.db)
    assert not asyncio.run(shell_for(rt, http).execute(command, confirmed=True, review=review)).success
    assert not http.created


def test_parallel_confirmations_cannot_create_two_libraries(folder):
    rt, _, _ = folder
    command, review = prepare(rt)

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        http = FakeLibrary(rt.store.db)
        send = http.post

        async def hold(path, **kwargs):
            if path == '/creator/libraries':
                entered.set()
                await release.wait()
            return await send(path, **kwargs)
        http.post = hold
        first, second = shell_for(rt, http), shell_for(rt, http)
        task = asyncio.create_task(first.execute(command, confirmed=True, review=review))
        await asyncio.wait_for(entered.wait(), 2)
        try:
            refused = await second.execute(command, confirmed=True, review=review)
            assert not refused.success and 'in progress' in refused.error
        finally:
            release.set()
        assert (await task).success and len(http.created) == 1
    asyncio.run(run())


@pytest.mark.parametrize('suffix', ['--new-library ""', '--new-library " "', '',
                                    '--new-library X --library 11111111-1111-4111-8111-111111111111',
                                    '--description X --library 11111111-1111-4111-8111-111111111111'])
def test_ambiguous_or_empty_destination_rejected(suffix):
    with pytest.raises(ValueError):
        prepare_command('moodle import folder ref ' + suffix)


@pytest.mark.parametrize('suffix', ['--to kb 12', '--new-kb X', '--single-file', '--library X --chunk-size 2000'])
def test_removed_options_point_to_the_library(suffix):
    for command in ('moodle import folder ref ', 'moodle import file ref ', 'moodle import course 10 --module 1 '):
        with pytest.raises(ValueError, match='--library ID'):
            prepare_command(command + suffix)


def test_validation_failure_does_not_suggest_a_name_collision(folder):
    rt, _, _ = folder
    command, review = prepare(rt)

    def reject(what, n):
        raise APIResponseError(422, 'Invalid request')

    http = FakeLibrary(rt.store.db, before=reject)
    result = asyncio.run(shell_for(rt, http).execute(command, confirmed=True, review=review))
    assert result.data['outcome'] == 'failed' and not http.uploads
    assert 'name' not in result.data['library_creation']['note']
