"""An activity's per-student slot follows a replacement key until the next reset."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from lamb.token_dealer.proxy_client import ProxyError
from lamb.token_dealer.worker import Worker
from tests.test_token_dealer import log, store, svc


@pytest.fixture
def lab(svc):
    service, proxy = svc
    current = datetime(2026, 12, 15, 3, 17, tzinfo=timezone.utc)
    worker = Worker(service.store, service.ledger, service.settings_for, service.client_for)
    aid, _ = service.configure_activity(1, 'course', 'teacher', ['m'], {}, slot_tokens=2000)
    kid = service.issue_key(aid, 'student', now=current)['key_id']

    def add(name, key, amount, minutes=0):
        at = current + timedelta(minutes=minutes)
        row = log(name, key, start=at.isoformat(), p=amount, c=0)
        service.ledger.record([row], service.store.key_index())

    def rotate():
        return service.rotate_key(aid, 'student', now=current)['key_id']

    def changes():
        return [(args[0], kwargs['budget_limits'][0]['max_budget'])
                for name, args, kwargs in proxy.calls if name == 'update_key' and kwargs.get('budget_limits')]

    with patch('time.time', return_value=current.timestamp()):
        yield SimpleNamespace(service=service, proxy=proxy, aid=aid, kid=kid, worker=worker,
                              rotate=rotate, add=add, changes=changes, now=current,
                              after=current.replace(minute=20))


def test_multiple_replacements_keep_the_same_interval_and_reset_once(lab):
    lab.add('earlier-slot', 'hash-1', 943, minutes=-10)
    lab.add('current-slot', 'hash-1', 68)
    lab.rotate()
    assert lab.changes() == [('hash-2', 0.001932)]
    lab.add('current-2', 'hash-2', 200)
    lab.rotate()
    assert lab.changes()[-1] == ('hash-3', 0.001732)
    lab.worker.reconcile(lab.now)
    assert len(lab.changes()) == 2
    lab.worker.reconcile(lab.after)
    lab.worker.reconcile(lab.after)
    assert lab.changes()[2:] == [('hash-3', 0.002)]


def test_frozen_total_and_late_rows_are_not_added_twice(lab):
    lab.proxy.spend_by_key['hash-1'] = 0.0011
    lab.add('earlier', 'hash-1', 750, minutes=-10)
    lab.rotate()
    assert lab.changes() == [('hash-2', 0.00165)]
    lab.add('late', 'hash-1', 350)
    lab.worker.reconcile(lab.now)
    assert len(lab.changes()) == 1
    lab.add('late-2', 'hash-1', 5)
    lab.worker.reconcile(lab.now)
    assert lab.changes()[-1] == ('hash-2', 0.001645)


def test_late_details_can_move_provisional_usage_to_an_earlier_interval(lab):
    lab.proxy.spend_by_key['hash-1'] = 0.0012
    lab.rotate()
    lab.add('earlier', 'hash-1', 1200, minutes=-12)
    lab.worker.reconcile(lab.now)
    assert lab.changes() == [('hash-2', 0.0008), ('hash-2', 0.002)]


def test_empty_slot_keeps_replacement_closed_until_reset(lab):
    lab.add('current', 'hash-1', 2000)
    new = lab.rotate()
    assert lab.service.store.get_sync_state('key:' + str(new))['applied'] == 'closed'
    assert ('block_key', ('hash-2',), {}) in lab.proxy.calls
    assert lab.worker.reconcile(lab.now)['opened'] == 0
    assert lab.worker.reconcile(lab.after)['opened'] == 1
    assert ('unblock_key', ('hash-2',), {}) in lab.proxy.calls


def test_teacher_block_survives_the_end_of_an_exhausted_interval(lab):
    lab.add('current', 'hash-1', 1900)
    new = lab.rotate()
    lab.add('lag', 'hash-1', 200)
    assert lab.worker.reconcile(lab.now)['closed'] == 1
    lab.service.block_student(new, now=lab.now)
    assert lab.worker.reconcile(lab.after)['opened'] == 0
    assert ('unblock_key', ('hash-2',), {}) not in lab.proxy.calls
    assert lab.service.unblock_student(new, now=lab.after)['opened'] == 1


def test_replacement_failure_retains_the_original_key(lab):
    lab.add('current', 'hash-1', 347)
    lab.proxy.fail.add('update_key')
    with pytest.raises(ProxyError):
        lab.rotate()
    assert lab.service.store.get_current_key(lab.aid, 'student')['id'] == lab.kid
    assert ('unblock_key', ('hash-1',), {}) in lab.proxy.calls
    assert lab.service.store.get_sync_state('slot:2') is None


def test_reconciliation_retries_restoring_the_next_slot(lab):
    lab.add('current', 'hash-1', 90)
    lab.rotate()
    lab.proxy.fail.add('update_key')
    assert lab.worker.reconcile(lab.after)['errors'] == 1
    lab.proxy.fail.clear()
    assert lab.worker.reconcile(lab.after)['errors'] == 0
    assert lab.changes()[-1] == ('hash-2', 0.002)


def test_displayed_slot_is_the_amount_carried_to_the_replacement(lab, monkeypatch):
    from lamb.token_dealer import lti, wiring
    monkeypatch.setattr(wiring, 'ledger', lambda: lab.service.ledger)
    lab.proxy.spend_by_key['hash-1'] = 0.0008
    lab.add('earlier', 'hash-1', 500, minutes=-10)
    lab.rotate()
    lab.add('new', 'hash-2', 70)
    lab.add('next-interval', 'hash-2', 50, minutes=5)
    _, slots = lti._usage(lab.service.store, lab.aid, 10)
    assert slots['student']['tokens'] == 370
    lab.add('late', 'hash-1', 300)
    _, slots = lti._usage(lab.service.store, lab.aid, 10)
    assert slots['student']['tokens'] == 370
