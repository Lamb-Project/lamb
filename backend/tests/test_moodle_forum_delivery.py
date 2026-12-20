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

    def stop(runtime, client, record, key, params, checkpoint):
        def cancelled():
            captured.append(True)
            raise TaskCancelled("Teacher stopped the task")
        return actual(runtime, client, record, key, params, cancelled)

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
