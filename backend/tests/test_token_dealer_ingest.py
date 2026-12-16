"""Token accounting through quiet days, worker interruptions and shared proxies."""
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from lamb.token_dealer.ledger import UsageLedger
from lamb.token_dealer.proxy_client import ProxyClient, ProxyError, ProxyUnavailable
from lamb.token_dealer.worker import Worker


def request(rid, key='one', start=9980, tokens=14):
    return {'request_id': rid, 'api_key': key, 'startTime': start, 'model_group': 'lab',
            'prompt_tokens': tokens, 'completion_tokens': 0, 'prompt': 'Excluded from ledger'}


class Gateway:
    def __init__(self):
        self.rows = []
        self.calls = []
        self.interrupt = False

    def iter_spend_logs(self, start, end):
        self.calls.append((start, end))
        yield from (row for row in self.rows if start <= row['startTime'] <= end)
        if self.interrupt:
            raise ProxyUnavailable('Private details omitted from logs')


@pytest.fixture
def rig(tmp_path):
    a, b = Gateway(), Gateway()
    settings = {1: 'first', 2: 'second', 3: 'first'}
    clients = {1: a, 2: b, 3: a}
    keys = {'one': (1, 10, 1), 'two': (2, 20, 2), 'three': (3, 30, 3)}
    sizes = []

    def key_index(tokens):
        sizes.append(len(tokens))
        return {key: keys[key] for key in tokens if key in keys}

    db = SimpleNamespace(organization_ids=lambda: list(settings), key_index=key_index,
                         pending_deletions=lambda: [], pending_revocations=lambda: [], reconcile_candidates=lambda: [])
    ledger = UsageLedger(tmp_path / 'ledger.db')
    worker = Worker(db, ledger, lambda org: SimpleNamespace(proxy_url=settings[org]), clients.get, overlap=600)
    return SimpleNamespace(worker=worker, ledger=ledger, a=a, b=b, keys=keys, sizes=sizes, settings=settings)


def test_quiet_gateway_does_not_replay_the_last_request_on_receipt_expiry(rig):
    rig.a.rows = [request('one-lecture')]
    for t in (10000, 10400, 96700, 100000):
        with patch('time.time', return_value=t):
            rig.worker.ingest(t)
            rig.ledger.prune_seen()
        assert rig.ledger.totals()[1]['tokens'] == 14
        assert rig.ledger.cursor('first') == t
    assert rig.a.calls[-1] == (96100, 100060)


def test_legacy_receipt_still_blocks_a_duplicate_on_first_scan_after_upgrade(rig):
    with closing(rig.ledger._conn()) as db, db:
        db.execute("INSERT INTO seen_request VALUES ('old', 9900)")
    rig.a.rows = [request('old'), request('new')]
    assert rig.worker.ingest(10000) == {'new': 1, 'skipped': 1, 'errors': 0}
    assert rig.ledger.totals()[1]['tokens'] == 14
    with closing(rig.ledger._conn()) as db:
        data = ' '.join(db.iterdump())
    assert 'Excluded from ledger' not in data and "'new'" not in data


def test_identical_request_ids_on_distinct_gateways_are_distinct_usage(rig):
    rig.a.rows = [request('repeat'), request('repeat'), request('another', 'three')]
    rig.b.rows = [request('repeat', 'two')]
    assert rig.worker.ingest(10000) == {'new': 3, 'skipped': 1, 'errors': 0}
    assert rig.worker.ingest(10100) == {'new': 0, 'skipped': 4, 'errors': 0}
    assert len(rig.a.calls) == len(rig.b.calls) == 2
    assert {key: row['tokens'] for key, row in rig.ledger.totals().items()} == {1: 14, 2: 14, 3: 14}


def test_gateway_cannot_claim_a_key_from_another_gateway(rig):
    rig.a.rows = [request('repeat', 'two', tokens=2000)]
    rig.b.rows = [request('repeat', 'two')]
    assert rig.worker.ingest(10000) == {'new': 1, 'skipped': 1, 'errors': 0}
    assert rig.ledger.totals()[2]['tokens'] == 14


def test_late_key_binding_can_be_attributed_on_overlap(rig):
    rig.a.rows = [request('early', 'pending')]
    assert rig.worker.ingest(10000)['skipped'] == 1
    rig.keys['pending'] = (4, 10, 1)
    assert rig.worker.ingest(10100)['new'] == 1
    assert rig.worker.ingest(10200)['new'] == 0
    assert rig.ledger.totals()[4]['tokens'] == 14


def test_failure_mid_scan_holds_position_and_does_not_block_other_proxies(rig, caplog):
    rig.a.rows = [request(str(i)) for i in range(1403)]
    rig.b.rows = [request('ok', 'two')]
    rig.a.interrupt = True
    assert rig.worker.ingest(10000) == {'new': 1001, 'skipped': 0, 'errors': 1}
    assert rig.ledger.cursor('first') == 6400 and rig.ledger.cursor('second') == 10000
    assert 'Private details' not in caplog.text
    rig.a.interrupt = False
    # A two-day interruption must not shrink the incomplete first scan.
    assert rig.worker.ingest(200000) == {'new': 403, 'skipped': 1001, 'errors': 0}
    assert rig.ledger.totals()[1]['tokens'] == 1403 * 14
    assert rig.ledger.totals()[2]['tokens'] == 14


def test_each_lookup_is_bounded_even_for_many_distinct_keys(rig):
    for i in range(1502):
        rig.keys[str(i)] = (1000 + i, 10, 1)
        rig.a.rows.append(request(str(i), str(i)))
    assert rig.worker.ingest(10000)['new'] == 1502
    assert rig.sizes == [500, 500, 500, 2]


@pytest.mark.parametrize('bad', [-1, True, 2.5, 'five', 2**64])
def test_bad_row_cannot_create_negative_credit_or_cost_other_students_their_usage(rig, bad):
    rig.a.rows = [request('a'), request('b', tokens=bad), request('c')]
    assert rig.worker.ingest(10000) == {'new': 2, 'skipped': 0, 'errors': 1}
    assert rig.ledger.totals()[1]['tokens'] == 28
    assert rig.ledger.cursor('first') == 6400
    rig.a.rows[1]['prompt_tokens'] = '7'
    assert rig.worker.ingest(10100) == {'new': 1, 'skipped': 2, 'errors': 0}
    assert rig.ledger.totals()[1]['tokens'] == 35


@pytest.mark.parametrize('answer', [{}, [], {'data': 42}, {'data': [], 'total_pages': -1},
                                     {'data': [{}], 'total_pages': 0}, {'data': [], 'total_pages': '2'}])
def test_incomplete_or_invalid_gateway_responses_are_not_a_successful_empty_window(answer):
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=answer))
    with closing(ProxyClient('http://proxy', 'test', transport=transport)) as client:
        with pytest.raises(ProxyError):
            list(client.iter_spend_logs(1, 100))


@pytest.mark.parametrize('bad', [{'request_id':None}, {'api_key':[]}, {'model_group':{} , 'model':['private']}])
def test_malformed_data_never_moves_the_window_or_stops_a_different_school(rig, bad):
    rig.a.rows = [{**request('a'), **bad}]
    rig.b.rows = [request('b', 'two')]
    assert rig.worker.ingest(10000) == {'new': 1, 'skipped': 0, 'errors': 1}
    assert rig.ledger.cursor('first') == 6400
    assert rig.ledger.cursor('second') == 10000
    assert rig.ledger.totals()[2]['tokens'] == 14


def test_a_failed_scan_keeps_receipts_until_a_complete_retry(rig, tmp_path, monkeypatch):
    from lamb.token_dealer import worker
    monkeypatch.setattr(worker, '_production', lambda: (rig.worker, str(tmp_path / 'fixture')))
    monkeypatch.setattr(worker.signal, 'signal', lambda *args: None)
    pruned = []
    monkeypatch.setattr(rig.ledger, 'prune_seen', pruned.append)
    rig.a.interrupt = True
    assert worker.main(['--once']) == 1
    assert pruned == []
    rig.a.interrupt = False
    rig.worker.overlap = 90000
    assert worker.main(['--once']) == 0
    assert len(pruned) == 1 and pruned[0] > rig.worker.overlap
