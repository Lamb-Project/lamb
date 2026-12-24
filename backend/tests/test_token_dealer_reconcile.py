"""An instructor and the timetable worker can act on the same key in either order."""
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import get_context
from threading import Event

import pytest

from lamb.token_dealer.ledger import UsageLedger
from lamb.token_dealer.proxy_client import ProxyUnavailable
from lamb.token_dealer.settings import Settings
from lamb.token_dealer.store import TokenDealerStore
from lamb.token_dealer.worker import Worker
from tests.test_token_dealer import MONDAY_1600_MADRID as during, MONDAY_1715_MADRID as after
from tests.test_token_dealer import FakeProxy, WEEKLY, store, svc  # noqa: F401


def classroom(svc, now=after):
    service, proxy = svc
    aid, _ = service.configure_activity(1, 'class', 'teacher', ['m'], WEEKLY, slot_tokens=4000)
    kid = service.issue_key(aid, 'student', now=now)['key_id']
    worker = Worker(TokenDealerStore(service.store.db), service.ledger, service.settings_for, service.client_for)
    proxy.calls.clear()
    return service, proxy, worker, aid, kid


@pytest.mark.parametrize('action', ['block', 'override', 'archive', 'revoke'])
def test_delayed_open_respects_instructor_action(svc, monkeypatch, action):
    service, proxy, worker, aid, kid = classroom(svc)
    rows = worker.store.reconcile_candidates()
    assert rows[0]['applied'] == 'closed'
    monkeypatch.setattr(worker.store, 'reconcile_candidates', lambda: rows)
    if action == 'block':
        assert not service.block_student(kid, now=during)['errors']
    elif action == 'override':
        assert not service.set_override(aid, 'closed', now=during)['errors']
    elif action == 'archive':
        service.store.update_activity(aid, status='archived')
    else:
        assert service.revoke_key(kid)
    proxy.calls.clear()
    assert worker.reconcile(during) == {'opened': 0, 'closed': 0, 'errors': 0}
    assert proxy.calls == []
    assert service.store.get_sync_state(f'key:{kid}')['applied'] == 'closed'


def test_delayed_close_respects_instructor_open(svc, monkeypatch):
    service, proxy, worker, aid, kid = classroom(svc, during)
    rows = worker.store.reconcile_candidates()
    monkeypatch.setattr(worker.store, 'reconcile_candidates', lambda: rows)
    assert not service.set_override(aid, 'open', now=after)['errors']
    worker.reconcile(after)
    assert 'block_key' not in proxy.names()
    assert service.store.get_sync_state(f'key:{kid}')['applied'] == 'open'


def test_block_waits_for_an_open_already_sent_to_the_gateway(svc, monkeypatch):
    service, proxy, worker, aid, kid = classroom(svc)
    started, release, recorded = Event(), Event(), Event()
    unblock, save = proxy.unblock_key, service.store.set_key_status

    def in_flight(token):
        started.set()
        assert release.wait(5)
        unblock(token)

    def record(*args):
        save(*args)
        recorded.set()

    monkeypatch.setattr(proxy, 'unblock_key', in_flight)
    monkeypatch.setattr(service.store, 'set_key_status', record)
    with ThreadPoolExecutor(max_workers=2) as pool:
        opening = pool.submit(worker.reconcile, during)
        try:
            assert started.wait(5)
            blocking = pool.submit(service.block_student, kid, now=during)
            # Other SQLite writers must be able to commit while the gateway is busy.
            assert recorded.wait(5)
            assert not blocking.done()
        finally:
            release.set()
        assert opening.result(timeout=5)['opened'] == 1
        assert blocking.result(timeout=5) == {'opened': 0, 'closed': 1, 'errors': 0}
    assert proxy.names() == ['unblock_key', 'block_key']
    assert service.store.get_sync_state(f'key:{kid}')['applied'] == 'closed'


def test_lost_open_reply_cannot_mask_a_later_block(svc, monkeypatch):
    service, proxy, worker, aid, kid = classroom(svc)
    unblock = proxy.unblock_key

    def no_reply(token):
        unblock(token)
        raise ProxyUnavailable('reply lost')

    monkeypatch.setattr(proxy, 'unblock_key', no_reply)
    assert worker.reconcile(during)['errors'] == 1
    assert service.block_student(kid, now=during)['closed'] == 1
    assert proxy.names() == ['unblock_key', 'block_key']
    assert service.store.get_sync_state(f'key:{kid}')['applied'] == 'closed'


def test_quiet_worker_uses_the_batch_snapshot_only(svc, monkeypatch):
    _, proxy, worker, _, _ = classroom(svc)

    def unexpected(*args):
        pytest.fail('A stable key needs no lock or second lookup')

    monkeypatch.setattr(worker.store, 'key_sync', unexpected, raising=False)
    assert not worker.reconcile(after)['errors']
    assert proxy.calls == []


def _separate_worker(db, usage, started, release, interrupt):
    proxy = FakeProxy()

    def before_ack(token):
        started.set()
        assert release.wait(15)
        if interrupt:
            raise SystemExit(0)  # Simulate a restart between sending and recording an open.

    proxy.unblock_key = before_ack
    worker = Worker(TokenDealerStore(db), UsageLedger(usage), lambda org: Settings(enabled=True, models=['m']), lambda org: proxy)
    assert worker.reconcile(during)['opened'] == 1


@pytest.mark.parametrize('interrupt', [False, True])
def test_web_and_separate_worker_agree_after_gateway_request(svc, monkeypatch, interrupt):
    service, proxy, _, aid, kid = classroom(svc)
    context = get_context('spawn')
    started, release, saved = context.Event(), context.Event(), Event()
    save = service.store.set_key_status

    def record(*args):
        save(*args)
        saved.set()

    monkeypatch.setattr(service.store, 'set_key_status', record)
    process = context.Process(target=_separate_worker, args=(service.store.db, service.ledger.path, started, release, interrupt))
    process.start()
    try:
        assert started.wait(15)
        assert service.store.get_sync_state(f'key:{kid}')['applied'] is None
        with ThreadPoolExecutor(max_workers=1) as pool:
            blocking = pool.submit(service.block_student, kid, now=during)
            try:
                assert saved.wait(5)
                assert not blocking.done()
            finally:
                release.set()
            assert blocking.result(timeout=10)['closed'] == 1
    finally:
        release.set()
        process.join(timeout=15)
    assert process.exitcode == 0
    assert proxy.names() == ['block_key']
    assert service.store.get_sync_state(f'key:{kid}')['applied'] == 'closed'


def test_rotation_keeps_a_retired_key_closed_when_deletion_needs_retry(svc, monkeypatch):
    service, proxy, worker, aid, kid = classroom(svc)
    started, release, preparing = Event(), Event(), Event()
    unblock, block = proxy.unblock_key, proxy.block_key
    sync = service.store.key_sync

    def in_flight(token):
        started.set()
        assert release.wait(5)
        unblock(token)

    def locking(key_id):
        preparing.set()
        return sync(key_id)

    def closing(token):
        block(token)
        preparing.set()

    monkeypatch.setattr(proxy, 'unblock_key', in_flight)
    monkeypatch.setattr(service.store, 'key_sync', locking)
    monkeypatch.setattr(proxy, 'block_key', closing)
    proxy.fail.add('delete_keys')
    with ThreadPoolExecutor(max_workers=2) as pool:
        opening = pool.submit(worker.reconcile, during)
        try:
            assert started.wait(5)
            rotating = pool.submit(service.rotate_key, aid, 'student', now=during)
            assert preparing.wait(5)
        finally:
            release.set()
        assert opening.result(timeout=5)['opened'] == 1
        assert rotating.result(timeout=5)['key_id'] != kid
    assert proxy.names().index('unblock_key') < proxy.names().index('block_key')
    assert [row['id'] for row in service.store.pending_deletions()] == [kid]
    proxy.fail.clear()
    proxy.calls.clear()
    assert not worker.reconcile(during)['errors']
    assert proxy.names()[0] == 'delete_keys'
    # The replacement key records its remaining allowance once, and then nothing is left to send.
    proxy.calls.clear()
    assert not worker.reconcile(during)['errors']
    assert proxy.calls == []
    assert service.store.get_sync_state(f'key:{kid}')['applied'] == 'deleted'


def test_override_after_a_lost_close_reply_reopens_the_class(svc, monkeypatch):
    service, proxy, worker, aid, kid = classroom(svc, during)
    block = proxy.block_key

    def no_reply(token):
        block(token)
        raise ProxyUnavailable('reply lost')

    monkeypatch.setattr(proxy, 'block_key', no_reply)
    assert worker.reconcile(after)['errors'] == 1
    assert service.set_override(aid, 'open', now=after)['opened'] == 1
    assert proxy.names() == ['block_key', 'unblock_key']
    assert service.store.get_sync_state(f'key:{kid}')['applied'] == 'open'


def test_retry_after_a_block_failure_does_not_depend_on_the_old_snapshot(svc):
    service, proxy, worker, _, kid = classroom(svc, during)
    proxy.fail.add('block_key')
    assert service.block_student(kid, now=during)['errors'] == 1
    assert service.store.get_sync_state(f'key:{kid}')['applied'] is None
    proxy.fail.clear()
    assert worker.reconcile(during)['closed'] == 1
    assert worker.reconcile(during)['closed'] == 0
    assert proxy.names() == ['block_key']
    assert service.store.get_sync_state(f'key:{kid}')['applied'] == 'closed'
