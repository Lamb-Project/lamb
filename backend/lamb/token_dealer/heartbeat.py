"""Report whether both worker jobs have completed recently, without taking the worker lock."""
import json
import logging
import math
import os
from pathlib import Path
import tempfile
import time


class Heartbeat:
    """Optional container-local health file. Write only after a worker owns the lock."""

    def __init__(self, path, reconcile_interval, ingest_interval):
        self.path = Path(path) if path else None
        self.jobs = {job: {'interval': period, 'finished': None, 'ok': False}
                     for job, period in (('reconcile', reconcile_interval), ('ingest', ingest_interval))}
        self._write()

    def completed(self, job, errors):
        if self.path:
            self.jobs[job].update(finished=time.monotonic(), ok=not errors)
            self._write()

    def _write(self):
        if not self.path:
            return
        try:
            with tempfile.TemporaryDirectory(dir=self.path.parent) as directory:
                temp = Path(directory) / 'pulse'
                temp.write_text(json.dumps(self.jobs))
                os.replace(temp, self.path)
        except OSError:
            # A failing diagnostic must not stop scheduled changes or usage processing.
            logging.getLogger(__name__).warning('Cannot publish worker health information')


def problem(path):
    if not path:
        return 'Worker health file is not configured'
    try:
        snapshot = json.loads(Path(path).read_text())
        for name in ('reconcile', 'ingest'):
            job = snapshot[name]
            if job['finished'] is None:
                return f'{name} has not finished yet'
            if job['ok'] is not True:
                return f'{name} reported errors'
            period = float(job['interval'])
            age = time.monotonic() - float(job['finished'])
            if not math.isfinite(period) or period <= 0 or not 0 <= age <= max(90, 3 * period):
                return f'{name} is overdue or its clock is invalid'
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return 'Worker health information unavailable'
    return ''


if __name__ == '__main__':
    issue = problem(os.getenv('TOKEN_DEALER_HEALTH_FILE'))
    if issue:
        print(issue)
        raise SystemExit(1)
