"""An approval after a lost Moodle response cannot silently post another copy."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from lamb.aac.liteshell.shell import LiteShell
from lamb.moodle.runtime import MoodleRuntime
from tests.test_moodle_runtime import runtime
from tests.test_moodle_scoped_reads import responses
from tests.test_moodle_store import stores
from tests.test_moodle_writes import POST, REPLY

OPTIONS = {"enabled": True, "base_url": "https://moodle.test", "mode": "full", "write_groups": ["forum"]}
REST = "https://moodle.test/webservice/rest/server.php"


@pytest.fixture
def forum(stores, tmp_path):
    rt = runtime(stores)
    rt.store.configure(OPTIONS)
    root = tmp_path / "teacher"
    calls = []
    _, read = responses()
    replies = []

    def respond(request):
        params = parse_qs(request.content.decode())
        if not params['wsfunction'][0].startswith('mod_forum_add_'):
            return read(request)
        calls.append(params)
        if replies:
            action = replies.pop(0)
            if callable(action):
                return action()
            return action
        return httpx.Response(200, json={'discussionid': 31, 'postid': 91})

    def open_session():
        session = MoodleRuntime(rt.store, cipher=rt._cipher, cache_root=root)
        shell = LiteShell('', '', 'fixture', 1, user_id=7, moodle=session)
        assert asyncio.run(shell.execute('moodle course get 10')).success
        return shell

    with respx.mock() as fake:
        fake.post(REST).mock(side_effect=respond)
        yield rt, open_session, calls, replies, root


def deliver(shell, command, *, confirmed=True):
    return asyncio.run(shell.execute(command, confirmed=confirmed))


@pytest.mark.parametrize('command', [REPLY, POST])
@pytest.mark.parametrize('response', ['gateway', 'timeout', 'missing_id', 'invalid_id', 'bad_json'])
def test_unconfirmed_delivery_survives_reopen_without_posting_a_second_copy(forum, command, response):
    rt, fresh, sent, replies, root = forum

    def lost():
        if response == 'timeout':
            raise httpx.ReadTimeout('network detail')
        if response == 'gateway':
            return httpx.Response(502, text='gateway detail')
        if response == 'bad_json':
            return httpx.Response(200, text='bad response')
        if response == 'invalid_id':
            return httpx.Response(200, json={'postid': 0, 'discussionid': -1})
        return httpx.Response(200, json={})

    replies.append(lost)
    first = deliver(fresh(), command)
    repeated = deliver(fresh(), command)
    assert len(sent) == 1
    assert not first.success and not repeated.success
    for result in (first, repeated):
        assert "Check" in result.error and "Moodle" in result.error
        assert 'detail' not in result.error and 'Approved' not in result.error
    records = list((root / 'forum-outcomes').rglob('*.json'))
    assert len(records) == 1
    saved = records[0].read_text()
    assert not any(word in saved for word in ('Example', 'Approved', 'moodle.test', 'fixture'))
    # A different proposal and a different target are unaffected.
    assert deliver(fresh(), command.replace('Approved', 'Another')).success
    assert deliver(fresh(), POST if command == REPLY else REPLY).success
    assert len(sent) == 3
    assert not deliver(fresh(), command).success
    assert len(sent) == 3


def test_reconnecting_the_same_teacher_does_not_clear_an_uncertain_reply(forum):
    rt, fresh, sent, replies, _ = forum
    replies.append(httpx.Response(502))
    assert not deliver(fresh(), REPLY).success
    original = rt.snapshot()['record']
    rt.store.disconnect()
    state = rt.store.snapshot()
    rt.store.save(original, expected_generation=state['generation'], expected_policy=state['policy'])
    assert not deliver(fresh(), REPLY + ' --forum-id 20 --discussion-id 30').success
    assert len(sent) == 1


def test_refusal_before_delivery_does_not_prevent_a_later_approved_post(forum):
    rt, fresh, sent, replies, _ = forum
    shell = fresh()
    assert not deliver(shell, POST, confirmed=False).success
    assert not deliver(shell, POST.replace('20', '999')).success
    assert not sent
    replies.append(httpx.Response(200, json={
        'exception': 'error', 'errorcode': 'nopermissions', 'message': 'Denied',
    }))
    assert not deliver(shell, POST).success
    assert deliver(fresh(), POST).success
    assert len(sent) == 2


def test_only_one_session_can_submit_the_same_approved_forum_reply(forum):
    _, fresh, sent, replies, _ = forum
    started, release = Event(), Event()

    def hold():
        started.set()
        assert release.wait(10)
        return httpx.Response(200, json={'postid': 91})

    a, b = fresh(), fresh()
    replies.append(hold)
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(deliver, a, REPLY)
        try:
            assert started.wait(10)
            blocked = deliver(b, REPLY)
            assert not blocked.success
            assert len(sent) == 1
        finally:
            release.set()
        result = running.result()
        assert result.success and result.data['post_id'] == 91
    assert len(sent) == 1


def test_stop_after_reservation_clears_the_receipt_if_the_call_has_not_started(forum, monkeypatch):
    from lamb.moodle import forum_delivery
    from lamb.moodle.forum_activity import TaskCancelled

    rt, fresh, sent, replies, root = forum
    shell = fresh()
    captured = []
    actual = forum_delivery.deliver

    def stop(runtime, client, record, key, params, checkpoint, *, check):
        def cancelled():
            captured.append(True)
            raise TaskCancelled("Teacher stopped the task")
        return actual(runtime, client, record, key, params, cancelled, check=check)

    with monkeypatch.context() as patch:
        patch.setattr(forum_delivery, "write_forum", lambda *_: pytest.fail("No call after Stop"))
        patch.setattr("lamb.moodle.runtime.deliver_forum", stop)
        assert not deliver(shell, REPLY).success
    assert captured == [True] and not sent
    assert deliver(fresh(), REPLY).success
    assert len(sent) == 1


def test_a_worker_exit_during_a_write_keeps_the_receipt(forum):
    _, fresh, sent, replies, _ = forum

    class Interrupted(BaseException):
        pass

    def lost():
        raise Interrupted

    replies.append(lost)
    with pytest.raises(Interrupted):
        deliver(fresh(), REPLY)
    assert not deliver(fresh(), REPLY).success
    assert len(sent) == 1


def test_no_write_without_a_durable_receipt(forum, monkeypatch):
    from lamb.moodle import forum_delivery

    _, fresh, sent, _, _ = forum

    def fail(*args):
        raise OSError("Disk unavailable")

    monkeypatch.setattr(forum_delivery, "atomic_json", fail)
    assert not deliver(fresh(), POST).success
    assert not sent


def test_a_valid_acknowledgement_survives_failed_cleanup(forum, monkeypatch):
    from lamb.moodle import forum_delivery

    _, fresh, sent, _, _ = forum
    actual = forum_delivery.atomic_json

    def save(path, data):
        if not data:
            raise OSError("Disk unavailable")
        return actual(path, data)

    monkeypatch.setattr(forum_delivery, "atomic_json", save)
    response = deliver(fresh(), REPLY)
    assert response.success and response.data["post_id"] == 91
    assert not deliver(fresh(), REPLY).success
    assert len(sent) == 1


@pytest.mark.parametrize("reason", ["invalidparameter", "invalidtoken", "requireloginerror"])
def test_a_real_refusal_is_not_a_gateway_failure(forum, reason):
    _, fresh, sent, replies, _ = forum
    replies.append(httpx.Response(200, json={
        "exception": "error", "errorcode": reason, "message": "Private text"
    }))
    denied = deliver(fresh(), REPLY)
    assert not denied.success and "Private text" not in denied.error and "rejected" in denied.error
    assert deliver(fresh(), REPLY).success
    assert len(sent) == 2


def test_different_person_course_or_target_does_not_match_an_earlier_attempt():
    from lamb.moodle.forum_delivery import delivery_name
    user = {"moodle_user_id": 70, "base_url": "https://moodle.test"}
    post = {"post_id": 31, "subject": "Subject", "message": "Approved"}
    key = "forum.reply"
    first = delivery_name(user, 10, key, post)
    assert delivery_name(user, 10, key, {**post, "forum_id":20, "discussion_id":30}) == first
    assert delivery_name(user, 11, key, post) != first
    assert delivery_name({**user, "moodle_user_id":71}, 10, key, post) != first
    assert delivery_name({**user, "base_url":"https://other.test"}, 10, key, post) != first
    assert delivery_name(user, 10, key, {**post, "post_id":32}) != first
    assert delivery_name(user, 10, "forum.post", {**post, "forum_id":31}) != first


@pytest.mark.parametrize("response", [
    {"postid": True}, {"postid": 3.75}, {"postid": "9_1"},
    {"exception": "error", "errorcode": "invalidresponse", "message": "Private text"},
    {"exception": "error", "errorcode": "plugin_error", "message": "Private text"},
])
def test_unrecognized_responses_keep_the_receipt(forum, response):
    _, fresh, sent, replies, _ = forum
    replies.append(httpx.Response(200, json=response))
    result = deliver(fresh(), REPLY)
    assert not result.success and "Check" in result.error and "Private text" not in result.error
    assert not deliver(fresh(), REPLY).success
    assert len(sent) == 1


@pytest.mark.parametrize("ack", ["91", 91])
def test_decimal_string_and_integer_acknowledgements_both_work(forum, ack):
    _, fresh, sent, replies, _ = forum
    replies.append(httpx.Response(200, json={"postid": ack}))
    result = deliver(fresh(), REPLY)
    assert result.success and result.data["post_id"] == 91
    assert len(sent) == 1


@pytest.mark.parametrize('reply', [True, False])
@pytest.mark.parametrize('visibility', ['first', 'delayed', 'absent', 'unreadable', 'similar', 'restart'])
def test_read_back_before_one_retry(tmp_path, monkeypatch, reply, visibility):
    from lamb.moodle import forum_delivery as delivery
    from types import SimpleNamespace
    from unittest.mock import Mock
    from time import time
    runtime = SimpleNamespace(cache_root=tmp_path, context={'course_id': 10},
                              store=SimpleNamespace(organization_id=17, owner_id=4))
    record = {'moodle_user_id': 7, 'base_url': 'https://moodle.test'}
    params = {'subject': 'Course & dates', 'message': 'Thank you', 'post_id': 90, 'forum_id': 20}
    key = 'forum.reply' if reply else 'forum.post'
    reader = Mock()
    attempts, reads, pauses = [], [], []
    target = SimpleNamespace(discussion=30, root=90)
    def verify(client, kind, fields, **kwargs):
        reads.append(kind)
        if visibility == 'unreadable':
            raise TimeoutError
        now = int(time())
        item = {'id': 91, 'subject': 'Course &amp; dates', 'message': '<p>Thank you</p>',
                'discussion': 30, 'userid': 7, 'created': now, 'timecreated': now,
                'parentid': 90, 'author': {'id': 7}}
        if visibility == 'similar':
            item['message'] += ' very much'
        rows = [] if visibility == 'absent' or (visibility == 'delayed' and len(reads) == 1) else [item]
        if reply:
            return target, [{'id': 90, 'timecreated': now - 20}, *rows]
        reader.call.side_effect = lambda method, **kw: {'discussions': rows if kw['page'] == 0 else []}
    def send(client, kind, fields):
        attempts.append((kind, fields.copy()))
        if len(attempts) == 1:
            if visibility == 'restart':
                raise Interrupted
            raise TimeoutError
        return {'post_id': 91} if reply else {'discussion_id': 30}
    class Interrupted(BaseException):
        pass
    monkeypatch.setattr(delivery, 'verify_forum_target', verify)
    monkeypatch.setattr(delivery, 'write_forum', send)
    monkeypatch.setattr(delivery, 'time', SimpleNamespace(time=time, sleep=pauses.append))
    def attempt():
        return delivery.deliver(runtime, None, record, key, params, lambda: None,
            check=lambda started: delivery.find_message(reader, record, key, params, runtime.context, started))
    if visibility == 'restart':
        with pytest.raises(Interrupted):
            attempt()
    if visibility in {'unreadable', 'similar'}:
        with pytest.raises(ValueError, match='Check again'):
            attempt()
        assert len(attempts) == 1 and len(reads) == 1
        visibility = 'first'
    result = attempt()
    assert len(attempts) == (2 if visibility == 'absent' else 1)
    assert all(pair == (key, params) for pair in attempts)
    if visibility != 'absent':
        assert result['verified'] and result['url'] == 'https://moodle.test/mod/forum/discuss.php?d=30#p91'
    assert pauses == ([delivery.RECHECK_SECONDS] if visibility in {'absent', 'delayed'} else [])
    attempt()  # A later intentional approval is a new post.
    assert len(attempts) == (3 if visibility == 'absent' else 2)


@pytest.mark.parametrize('behind', [0, 1, 120])
@pytest.mark.parametrize('command', [REPLY, POST])
def test_real_transport_rechecks_the_course_and_finds_the_saved_post(stores, tmp_path, command, behind):
    import time
    rt = runtime(stores)
    rt.store.configure(OPTIONS)
    reads, read = responses()
    writes = []
    def respond(request):
        params = parse_qs(request.content.decode())
        operation = params['wsfunction'][0]
        if operation.startswith('mod_forum_add_'):
            writes.append(operation)
            return httpx.Response(502)
        if writes:
            # Moodle keeps its own clock. A slower one is measured from before the attempt.
            now = begun - behind if behind else int(time.time())
            if command == POST and operation == 'mod_forum_get_forum_discussions':
                assert params['sortorder'] == ['3']
                if params['page'] != ['0']:
                    return httpx.Response(200, json={'discussions': []})
                return httpx.Response(200, json={'discussions': [
                    {'id': 91, 'discussion': 31, 'subject': 'Example', 'message': '<p>Approved</p>',
                     'userid': 70, 'created': now, 'forum': 20}]})
            if command == REPLY and operation == 'mod_forum_get_discussion_posts':
                return httpx.Response(200, json={'posts': [
                    {'id': 90, 'discussionid': 30, 'timecreated': now - 60},
                    {'id': 91, 'discussionid': 30, 'parentid': 90, 'subject': 'Re:', 'message': 'Approved',
                     'author': {'id': 70}, 'timecreated': now}]})
        return read(request)
    with respx.mock() as fake:
        fake.post(REST).mock(side_effect=respond)
        session = MoodleRuntime(rt.store, cipher=rt._cipher, cache_root=tmp_path)
        shell = LiteShell('', '', 'fixture', 1, user_id=7, moodle=session)
        assert deliver(shell, 'moodle course get 10').success
        begun = int(time.time())
        result = deliver(shell, command)
        # A post dated before the attempt may be an earlier one, so the teacher checks. Never a second copy.
        if behind:
            assert not result.success and 'Check again' in result.error
        else:
            assert result.success and result.data['verified'] and result.data['url'].endswith('#p91')
        assert len(writes) == 1
        assert sum(fn == 'core_course_get_contents' for fn, _ in reads) >= 2


def test_old_pins_favourites_and_short_pages_cannot_hide_recent_discussions():
    from lamb.moodle.forum_delivery import recent_discussions
    from unittest.mock import Mock
    reader = Mock()
    reader.call.side_effect = [
        {'discussions': [{'discussion': 1, 'created': 70, 'pinned': True}]},
        {'discussions': [{'discussion': 2, 'created': 70, 'pinned': False, 'starred': True}]},
        {'discussions': [{'discussion': 3, 'created': 110, 'pinned': False},
                         {'discussion': 4, 'created': 65, 'pinned': False}]}]
    assert [r['discussion'] for r in recent_discussions(reader, 19, 100)] == [3]
    assert all(call.kwargs['sortorder'] == 3 for call in reader.call.call_args_list)


@pytest.mark.parametrize("refusal", ["service", "token"])
def test_a_refused_resend_keeps_the_unconfirmed_first_attempt(forum, monkeypatch, refusal):
    from lamb.moodle import forum_delivery
    from lamb.moodle.client import MoodleAPIError
    _, fresh, _, _, root = forum
    session = fresh().moodle
    attempts = []

    def write(*_):
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ReadTimeout("Reply lost")
        if refusal == "service":
            raise forum_delivery.MoodleRefused("Refused")
        raise MoodleAPIError("Refused", error_code="invalidtoken")

    monkeypatch.setattr(forum_delivery, "write_forum", write)
    monkeypatch.setattr(forum_delivery, "RECHECK_SECONDS", 0)
    record = {"moodle_user_id": 70, "base_url": "https://moodle.test"}
    with pytest.raises((ValueError, forum_delivery.MoodleRefused)):
        forum_delivery.deliver(session, None, record, "forum.reply", {"post_id": 31, "subject": "Subject", "message": "Approved"},
                               lambda: None, check=lambda started: None)
    assert len(attempts) == 2
    pending = next((root / "forum-outcomes").rglob("pending.json"))
    assert forum_delivery.forum_records.pending(pending)
