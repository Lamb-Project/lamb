"""Health depends on both scheduled jobs. No web server or gateway is queried by the probe."""
from types import SimpleNamespace
import pytest

from lamb.token_dealer import heartbeat, timing, worker


def test_reconcile_and_ingest_must_each_finish_and_recover(tmp_path, monkeypatch):
    stamp = tmp_path / 'jobs.json'
    now = [1234.0]
    monkeypatch.setattr(heartbeat, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    assert heartbeat.problem(stamp)
    pulse = heartbeat.Heartbeat(stamp, 10, 60)
    assert 'reconcile' in heartbeat.problem(stamp)
    pulse.completed('reconcile', 0)
    assert 'ingest' in heartbeat.problem(stamp)
    pulse.completed('ingest', 0)
    assert not heartbeat.problem(stamp)
    now[0] += 91
    assert 'reconcile' in heartbeat.problem(stamp)
    pulse.completed('reconcile', 0)
    assert not heartbeat.problem(stamp)
    now[0] += 90
    assert 'ingest' in heartbeat.problem(stamp)
    pulse.completed('ingest', 1)
    assert 'reported errors' in heartbeat.problem(stamp)
    pulse.completed('ingest', 0)
    assert not heartbeat.problem(stamp)
    heartbeat.Heartbeat(stamp, 10, 60)
    assert heartbeat.problem(stamp)


def test_missing_or_damaged_monitor_cannot_stop_control_loop(tmp_path):
    assert heartbeat.problem(None)
    bad = tmp_path / 'gone' / 'jobs'
    pulse = heartbeat.Heartbeat(bad, 30, 60)
    pulse.completed('ingest', 0)
    assert heartbeat.problem(bad)
    damaged = tmp_path / 'partial'
    damaged.write_text('{"ingest":')
    assert heartbeat.problem(damaged)


def test_daemon_signals_health_but_manual_check_does_not_replace_it(tmp_path, monkeypatch):
    path = tmp_path / 'pulse'
    monkeypatch.setenv('TOKEN_DEALER_HEALTH_FILE', str(path))
    stop = []
    monkeypatch.setattr(worker, 'signal', SimpleNamespace(SIGTERM=15, signal=lambda sig, cb:stop.append(cb)))
    monkeypatch.setattr(worker, 'time', SimpleNamespace(time=lambda:1234, sleep=lambda _:stop[-1]()))
    daemon = SimpleNamespace(ledger=SimpleNamespace(prune_seen=lambda *_:0), overlap=120,
        reconcile=lambda:dict(opened=0,closed=0,errors=0), ingest=lambda:dict(new=0,errors=0))
    args = SimpleNamespace(once=False, reconcile_every=30, ingest_every=60)
    assert worker.run(daemon, args)==0 and not heartbeat.problem(path)
    saved = path.read_bytes()
    args.once = True
    daemon.ingest = lambda:dict(new=0,errors=1)
    assert worker.run(daemon, args)==1 and path.read_bytes()==saved


@pytest.mark.parametrize('bad', ['inf', '-Infinity', 'nan'])
def test_non_finite_intervals_cannot_disable_a_job(monkeypatch, bad):
    monkeypatch.setenv('TOKEN_DEALER_RECONCILE_SECONDS', bad)
    monkeypatch.setenv('TOKEN_DEALER_INGEST_SECONDS', bad)
    assert timing.reconcile_seconds()==30 and timing.ingest_seconds()==60
