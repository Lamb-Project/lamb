"""Resume the approved subset without replaying completed work or prompting for terminal failures."""
import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from lamb.aac.liteshell.shell import ShellResult
from lamb.aac.liteshell.http_client import APIResponseError
from lamb.moodle.imports import store_for_runtime
from lamb.moodle.runtime import MoodleRuntime
from tests.test_moodle_folders import folder, listed, reviewed
from tests.moodle_library import FakeLibrary, shell_for
from tests.test_moodle_new_library import prepare
from tests.test_moodle_store import stores


def run(shell, command, **kw):
    response = asyncio.run(shell.execute(command, **kw))
    assert response.success, response.error
    return response.data


def client(rt, upload=None, **kw):
    http = FakeLibrary(rt.store.db, before=upload and (lambda what, n: upload(n) if what == 'upload' else None), **kw)
    return shell_for(rt, http), http


def interrupt(rt, new=False):
    cmd, approved = prepare(rt) if new else reviewed(rt, listed(rt))
    # Stop between two files without losing the durable list.
    def pause(n):
        if n == 1:
            assert rt.execute('folder.stop', {'batch_id': approved['review_id']})['stopping']
    shell, http = client(rt, pause)
    data = run(shell, cmd, confirmed=True, review=approved)
    assert data['stopped']
    assert data['outcome']=='retryable' and data['counts']=={'completed':1,'not_started':2}
    assert data['can_continue'] and len(http.uploads)==1
    return shell, http, data


def reconnect(rt, user=70):
    snap = rt.store.snapshot()
    token = rt._cipher.encrypt('rotated',organization_id=1,owner_id=7,base_url='https://moodle.test')
    rt.store.save(dict(snap['record'],token_encrypted=token,moodle_user_id=user),
                  expected_generation=snap['generation'],expected_policy=snap['policy'])
    return MoodleRuntime(rt.store, cipher=rt._cipher, cache_root=rt.cache_root)


@pytest.mark.parametrize('new', [True, False])
def test_cross_session_resume_with_rotation_reads_only_pending_and_never_adopts_changes(folder, new):
    rt, state, download = folder
    shell, http, initial = interrupt(rt,new)
    before = len(download.calls)
    state['files']['/same.md'] = b'changed after completion'
    state['files']['/unit/deep/lesson.html'] = b'edited while paused'
    state['files']['/added.md'] = b'unapproved'
    shell.moodle = reconnect(rt)
    info = run(shell,'moodle folder status '+initial['batch_id'])
    assert info['outcome']=='retryable'
    result = run(shell,info['next_command'],confirmed=True)
    assert result['outcome']=='terminal_partial' and result['counts']=={'completed':2,'source_changed':1}
    assert result['next_command'] is None and not result['can_continue']
    assert len(download.calls)-before == 1
    assert http.titles == ['same.md','unit/same.md'] and len(http.created) == int(new)
    assert run(shell,info['next_command']) == result


def test_new_session_unchanged_files_complete_once_and_old_account_loses_access(folder):
    rt, state, download = folder
    shell, http, initial = interrupt(rt)
    before = len(download.calls)
    shell.moodle = reconnect(rt,71)
    wrong = asyncio.run(shell.execute(initial['next_command'],confirmed=True))
    assert not wrong.success and len(http.uploads)==1
    shell.moodle = reconnect(rt)
    with patch('lamb.moodle.runtime.MoodleScope.require_teacher', side_effect=PermissionError('role revoked')):
        assert not asyncio.run(shell.execute(initial['next_command'],confirmed=True)).success
    with patch.object(rt.store.db,'get_library', return_value=None):
        assert not asyncio.run(shell.execute(initial['next_command'],confirmed=True)).success
    assert len(download.calls)==before
    result = run(shell,initial['next_command'],confirmed=True)
    assert result['outcome']=='completed' and len(set(http.titles))==len(http.uploads)==3
    assert len(download.calls)==before+2
    assert run(shell,initial['next_command'])['next_command'] is None
    assert len(download.calls)==before+2


@pytest.mark.parametrize('all_failed', [True,False])
def test_terminal_refusal_is_file_local_and_returns_no_continuation(folder,all_failed):
    rt, _, download = folder
    def answer(n):
        if n==1 or all_failed:
            raise APIResponseError(403,'not allowed')
    shell, http = client(rt, answer)
    cmd, approval = reviewed(rt,listed(rt))
    data = run(shell,cmd,confirmed=True,review=approval)
    assert data['outcome'] == ('failed' if all_failed else 'terminal_partial')
    assert data['next_command'] is None and not data['can_continue']
    assert data['files'][0]['status']=='failed' and data['files'][0]['action']
    before = len(download.calls)
    finish = 'moodle folder finish '+data['batch_id']
    assert run(shell, finish)==data
    assert len(download.calls)==before and len(http.uploads)==3


def test_bad_row_cannot_destroy_unrelated_rows_or_trigger_duplicate(folder):
    rt, _, _ = folder
    shell, http, initial = interrupt(rt)
    storage = store_for_runtime(rt)
    ticket = storage.get('reviews',initial['batch_id'])
    storage.put('reviews',ticket['children'][0],{'corrupt':True})
    result = run(shell,initial['next_command'],confirmed=True)
    assert result['counts']=={'completed':2,'unreadable':1}
    assert len(set(http.titles))==len(http.uploads)==3
    assert result['outcome']=='terminal_partial' and result['next_command'] is None


def test_waiting_for_the_library_does_not_read_moodle_again(folder):
    rt, state, download = folder
    cmd, approval = reviewed(rt,listed(rt))
    answers = [OSError('lost reply')]
    def conversion(item):
        if answers: raise answers.pop()
        return {'status': 'ready'}
    shell, http = client(rt, conversion=conversion)
    result = run(shell,cmd,confirmed=True,review=approval)
    assert result['outcome']=='running'
    before = len(download.calls)
    state['files'].clear()
    resumed = run(shell,result['next_command'],confirmed=True)
    assert resumed['outcome']=='completed' and len(http.uploads)==3
    assert len(download.calls)==before


def test_a_document_the_library_cannot_convert_says_why_and_can_be_retried(folder):
    rt, _, _ = folder
    answers = [{'status': 'failed', 'error_message': 'No text was found.', 'problem': 'no_text'}]
    shell, http = client(rt, conversion=lambda item: answers.pop() if answers else {'status': 'ready'})
    cmd, approval = reviewed(rt, listed(rt))
    data = run(shell, cmd, confirmed=True, review=approval)
    assert data['outcome'] == 'terminal_partial' and data['files'][0]['reason'] == 'No text was found.'
    assert data['files'][0]['result']['problem'] == 'no_text'
    assert run(shell, data['retry_command'])['outcome'] == 'completed'


def test_a_retry_of_a_changed_source_asks_for_a_new_review(folder):
    rt, state, _ = folder
    answers = [{'status': 'failed'}]
    shell, http = client(rt, conversion=lambda item: answers.pop() if answers else {'status': 'ready'})
    cmd, approval = reviewed(rt, listed(rt))
    data = run(shell, cmd, confirmed=True, review=approval)
    state['files']['/same.md'] = b'other text, longer'
    again = run(shell, data['retry_command'])
    assert again['counts'] == {'completed': 2, 'source_changed': 1} and 'retry_command' not in again
    assert len(http.uploads) == 3


def library_limit(seconds, refusals):
    """The Library refuses the second document of the batch, as often as asked."""
    def upload(n):
        if n > 1 and refusals:
            refusals.pop()
            raise APIResponseError(429, 'Library import limit reached.',
                                   {'Retry-After': str(seconds), 'X-LAMB-Error': 'library_import_limit'})
    return upload


def test_a_batch_waits_a_moment_for_the_library_limit(folder):
    rt, _, _ = folder
    shell, http = client(rt, library_limit(1, [1, 1]))
    cmd, approval = reviewed(rt, listed(rt))
    data = run(shell, cmd, confirmed=True, review=approval)
    assert data['outcome'] == 'completed' and data['counts'] == {'completed': 3}
    assert len(http.uploads) == 5 and len(http.items) == 3


def test_a_long_library_limit_leaves_the_rest_to_resume(folder):
    rt, _, _ = folder
    refusals = [1]
    shell, http = client(rt, library_limit(3000, refusals))
    cmd, approval = reviewed(rt, listed(rt))
    data = run(shell, cmd, confirmed=True, review=approval)
    # It stops at the first refusal: the third document is not sent only to be refused too.
    assert data['counts'] == {'completed': 1, 'retryable': 1, 'not_started': 1} and len(http.uploads) == 2
    assert data['outcome'] == 'retryable' and data['can_continue'] and 'retry_command' not in data
    refused = data['files'][1]
    assert refused['result']['not_before'] in refused['action'] and 'Nothing was imported' in refused['reason']
    again = run(shell, data['next_command'], confirmed=True)
    assert again['outcome'] == 'completed' and again['files'][1]['import_id'] == refused['import_id']


def test_a_batch_that_waits_for_the_library_can_be_stopped(folder):
    rt, _, _ = folder
    cmd, approval = reviewed(rt, listed(rt))
    limit = library_limit(60, [1])

    def upload(n):
        if n == 2:
            rt.execute('folder.stop', {'batch_id': approval['review_id']})
        limit(n)
    shell, http = client(rt, upload)
    started = time.monotonic()
    data = run(shell, cmd, confirmed=True, review=approval)
    assert time.monotonic() - started < 20
    assert data['stopped'] and data['counts'] == {'completed': 1, 'retryable': 1, 'not_started': 1}


def test_the_client_keeps_the_time_to_wait():
    import httpx
    from lamb.aac.liteshell.http_client import AsyncLambClient
    answer = httpx.Response(429, json={'detail': 'Wait.'}, headers={'retry-after': '42', 'x-lamb-error': 'library_import_limit'})
    with pytest.raises(APIResponseError) as refused:
        AsyncLambClient._handle_response(None, answer)
    assert (refused.value.retry_after, refused.value.reason) == (42, 'library_import_limit')


@pytest.mark.parametrize('outcome',['failed','terminal_partial'])
def test_terminal_batch_never_asks_aac_for_another_confirmation(outcome):
    from tests.test_aac_legacy import agent,tool
    a, _, shell = agent([])
    shell.execute.return_value = ShellResult(True,data={'status':'partial','outcome':outcome,'can_continue':False})
    result = asyncio.run(a._execute_tool(tool('moodle folder finish batch')))
    assert not a.pending_action and result['data']['outcome'] == outcome


def test_temporary_download_then_conversion_failure_and_quota_recovery(folder):
    from lamb.moodle.documents import TemporaryDownloadError
    import lamb.moodle.batch_resume as resume
    rt, state, download = folder
    shell, http, data = interrupt(rt)
    errors = [TemporaryDownloadError('read paused'), ValueError('private converter crash')]
    def fail(*args):
        raise errors.pop(0)
    with patch.object(resume, 'prepared_source',side_effect=fail):
        first = run(shell,data['next_command'],confirmed=True)
    assert first['counts']=={'completed':1,'retryable':1,'conversion_failed':1}
    assert 'private converter' not in json.dumps(first) and len(http.uploads)==1
    used = sum(p.stat().st_size for p in store_for_runtime(rt).root.rglob('*.json'))
    with patch('lamb.moodle.import_store.MAX_OWNER_BYTES', used-1):
        refused = asyncio.run(shell.execute(first['next_command'],confirmed=True))
        assert not refused.success and 'full' in refused.error
    final = run(shell,first['next_command'],confirmed=True)
    assert final['counts']=={'completed':2,'conversion_failed':1} and len(http.uploads)==2
    assert final['outcome']=='terminal_partial' and not final['can_continue']


def test_credential_rotation_does_not_transfer_an_unused_approval(folder):
    rt, _, _ = folder
    shell, http = client(rt)
    command, approved = reviewed(rt,listed(rt))
    shell.moodle = reconnect(rt)
    assert not asyncio.run(shell.execute(command,confirmed=True,review=approved)).success
    assert not asyncio.run(shell.execute('moodle folder finish '+approved['review_id'],confirmed=True)).success
    assert not http.uploads


@pytest.mark.asyncio
async def test_long_import_keeps_running_and_reports_each_file(folder):
    rt, _, _ = folder
    cmd, approved = reviewed(rt, listed(rt))
    shell, http = client(rt)
    events = []
    class Bridge:
        async def emit(self, event):
            events.append(event)
        async def request(self):
            pass
    shell.frontend = Bridge().request
    with patch('lamb.moodle.folders.time', SimpleNamespace(time=time.time, monotonic=Mock(side_effect=[0, 0, 70]))):
        result = await shell.execute(cmd, confirmed=True, review=approved)
    assert result.success and result.data['outcome'] == 'completed' and len(http.uploads) == 3
    assert [e['current'] for e in events if e['status'] == 'moodle_batch'] == [1, 2, 3]


@pytest.mark.asyncio
async def test_disconnect_does_not_cancel_approved_work(folder):
    from lamb.moodle.batch_worker import _tasks
    rt, _, _ = folder
    cmd, approved = reviewed(rt, listed(rt))
    shell, http = client(rt)
    entered, release = asyncio.Event(), asyncio.Event()
    post = http.post
    async def hold(*args, **kwargs):
        entered.set()
        await release.wait()
        return await post(*args, **kwargs)
    http.post = hold
    turn = asyncio.create_task(shell.execute(cmd, confirmed=True, review=approved))
    await asyncio.wait_for(entered.wait(), 5)
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn
    release.set()
    await asyncio.gather(*tuple(_tasks))
    assert len(set(http.titles)) == 3


def test_access_is_checked_before_each_new_file(folder):
    rt, _, _ = folder
    cmd, approved = reviewed(rt, listed(rt))
    shell, http = client(rt)
    with patch.object(rt, 'validate_result_binding', side_effect=[None, PermissionError('lost role')]):
        result = asyncio.run(shell.execute(cmd, confirmed=True, review=approved))
    assert not result.success and len(http.uploads) == 1
    resumed = run(shell, 'moodle folder finish ' + approved['review_id'])
    assert resumed['outcome'] == 'completed' and len(set(http.titles)) == len(http.uploads) == 3


def test_retry_selects_only_a_definite_refusal(folder):
    rt, _, _ = folder
    def answer(n):
        if n == 2:
            raise APIResponseError(403, 'not allowed')
    shell, http = client(rt, answer)
    cmd, approval = reviewed(rt, listed(rt))
    data = run(shell, cmd, confirmed=True, review=approval)
    assert data['counts'] == {'completed': 2, 'failed': 1}
    again = run(shell, data['retry_command'])
    assert len(http.uploads) == 4 and http.titles[3] == http.titles[1]
    assert again['outcome'] == 'completed' and 'retry_command' not in again
    run(shell, data['retry_command'])
    assert len(http.uploads) == 4


@pytest.mark.parametrize('new', [True, False])
def test_a_slow_terminal_import_returns_the_number_to_follow_it(folder, monkeypatch, new):
    from lamb.moodle import batch_worker
    rt, _, _ = folder
    rt.document_endpoint = True
    cmd, approved = prepare(rt) if new else reviewed(rt, listed(rt))
    shell, http = client(rt)
    monkeypatch.setattr(batch_worker, 'REPLY_SECONDS', 0)

    async def follow():
        started = await shell.execute(cmd, confirmed=True, review=approved)
        assert started.success, started.error
        assert started.data['status'] == 'running' and started.data['batch_id'] == approved['review_id']
        assert started.result_binding['course_id'] == 10
        await asyncio.gather(*batch_worker._tasks)
        return await shell.execute(started.data['next_command'])

    result = asyncio.run(follow())
    assert result.success, result.error
    assert result.data['outcome'] == 'completed' and len(http.uploads) == 3
