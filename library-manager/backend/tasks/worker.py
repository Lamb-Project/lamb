"""Process persistent imports with one killable plugin process per worker slot."""

import asyncio
import json
import logging
import os
import shutil
import signal
import sys
import tempfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from config import DATA_DIR, IMPORT_TASK_TIMEOUT_SECONDS, MAX_CONCURRENT_IMPORTS
from database.connection import get_session_direct
from database.models import ContentItem, ImportJob
from plugins.base import PluginRegistry
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_semaphore: asyncio.Semaphore | None = None
_poll_task: asyncio.Task | None = None
_active: set[asyncio.Task] = set()
_WORK = DATA_DIR / ".import-work"
_running = False

# In-memory store for API keys — never written to disk.
# Maps job_id → api_keys dict. Entries are removed once the worker picks them up.
_job_api_keys: dict[str, dict[str, str]] = {}

# How often (seconds) the worker checks for new pending jobs.
_POLL_INTERVAL = 2.0


def store_api_keys(job_id: str, api_keys: dict[str, str] | None) -> None:
    """Hold API keys in memory for a job until the worker picks it up.

    Called by import_service after committing the job to SQLite. The keys
    live only in this dict and are popped by the worker when processing
    starts. If the service restarts before the worker picks up the job,
    the keys are lost and the import will run without them (plugins that
    need keys will fail and the job will be marked failed).

    Args:
        job_id: The import job ID.
        api_keys: API keys dict, or None.
    """
    if api_keys:
        _job_api_keys[job_id] = api_keys


def discard_job_keys(job_ids) -> None:
    """Drop in-memory credentials for imports removed with their targets."""
    for job_id in job_ids:
        _job_api_keys.pop(job_id, None)


def is_worker_running() -> bool:
    """Check if the worker loop is active."""
    return _running


def _get_db() -> Session:
    """Obtain a database session outside of the FastAPI request cycle."""
    return get_session_direct()


def _claim(job_id: str) -> dict | None:
    with _get_db() as db:
        job = db.get(ImportJob, job_id)
        if job is None or job.status != "pending":
            return None
        item = db.get(ContentItem, job.content_item_id)
        if item is None:
            job.status = "failed"
            job.error_message = "The item was removed before import."
            job.completed_at = datetime.now(UTC)
            db.commit()
            return None
        job.status = "processing"
        job.started_at = datetime.now(UTC)
        job.attempts += 1
        db.commit()
        return {
            "plugin": job.plugin_name,
            "params": json.loads(job.plugin_params) if job.plugin_params else {},
            "source": job.source_path or job.source_url,
            "file": job.source_path,
            "filename": item.original_filename,
            "item": item.id,
            "organization": job.organization_id,
            "library": job.library_id,
            "title": job.title,
        }


def _fail(job_id: str, message: str, *, timed_out: bool = False) -> None:
    with _get_db() as db:
        job = db.get(ImportJob, job_id)
        if not job or job.status != "processing":
            return
        job.status = "failed"
        job.error_message = message
        job.completed_at = datetime.now(UTC)
        item = db.get(ContentItem, job.content_item_id)
        if item:
            item.status = "failed"
            item.error_message = message
            if timed_out:
                item.processing_stats = json.dumps(
                    {
                        "timed_out": True,
                        "timeout_seconds": IMPORT_TASK_TIMEOUT_SECONDS,
                    }
                )
        db.commit()


async def _run_plugin(request: dict, stage: Path) -> None:
    """Bound a fresh process group, including any external conversion helpers."""
    request["module"] = PluginRegistry.plugin_module(request["plugin"])
    request["stage"] = str(stage)
    payload = json.dumps(request).encode()
    env = {
        name: value
        for name, value in os.environ.items()
        if name
        in {
            "PATH",
            "PYTHONPATH",
            "LANG",
            "LC_ALL",
            "TZ",
            "PYTHONDONTWRITEBYTECODE",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NO_PROXY",
            "http_proxy",
            "https_proxy",
            "no_proxy",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
            "REQUESTS_CA_BUNDLE",
            "PERMALINK_PREFIX",
        }
        or name.startswith("PLUGIN_")
    }
    backend = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (backend, env.get("PYTHONPATH"))))
    env["TMPDIR"] = env["HOME"] = str(stage)
    # Keys travel only over a one-way pipe. Plugin output and exception text
    # can include private material, so neither is forwarded to service logs.
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "tasks.plugin_process",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        env=env,
        start_new_session=True,
    )
    try:
        await asyncio.wait_for(proc.communicate(payload), timeout=IMPORT_TASK_TIMEOUT_SECONDS)
        if proc.returncode:
            raise RuntimeError("Plugin process failed")
    finally:
        # A plugin may have launched a converter of its own. Always stop the
        # whole private session, even on service shutdown, and reap our child
        # before reusing its slot.
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()


def _publish(job_id: str, stage: Path) -> None:
    from services.import_service import publish_import

    with _get_db() as db:
        publish_import(db, job_id, stage)


async def _process_job_async(job_id: str) -> None:
    keys = _job_api_keys.pop(job_id, {})
    stage = None
    try:
        request = _claim(job_id)
        if request is None:
            return
        request["api_keys"] = keys
        _WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(dir=_WORK, prefix="job-"))
        try:
            await _run_plugin(request, stage)
        except TimeoutError:
            logger.warning("Job %s stopped after %ds", job_id, IMPORT_TASK_TIMEOUT_SECONDS)
            _fail(
                job_id,
                f"Import timed out after {IMPORT_TASK_TIMEOUT_SECONDS} seconds.",
                timed_out=True,
            )
            return
        # Defer cancellation during the short final rename + database commit.
        # Only plugin execution runs in the killable subprocess.
        publication = asyncio.create_task(asyncio.to_thread(_publish, job_id, stage))
        try:
            await asyncio.shield(publication)
        except asyncio.CancelledError:
            await publication
            raise
    except Exception as exc:
        logger.error("Job %s failed (%s)", job_id, type(exc).__name__)
        _fail(job_id, "Import failed. Check the source file and plugin settings.")
    finally:
        if stage:
            await asyncio.to_thread(shutil.rmtree, stage, ignore_errors=True)


_dispatched: set[str] = set()


async def _poll_loop() -> None:
    """Continuously poll for pending jobs and dispatch them.

    Each pending job is dispatched as an ``asyncio.Task`` guarded by
    the semaphore, so at most ``MAX_CONCURRENT_IMPORTS`` jobs run
    concurrently. The ``_dispatched`` set prevents the same job from
    being dispatched twice between poll cycles.
    """
    while _running:
        db = _get_db()
        try:
            pending_jobs = (
                db.query(ImportJob)
                .filter(ImportJob.status == "pending")
                .order_by(ImportJob.created_at.asc())
                .limit(MAX_CONCURRENT_IMPORTS)
                .all()
            )
            job_ids = [j.id for j in pending_jobs if j.id not in _dispatched]
        finally:
            db.close()

        for job_id in job_ids:
            _dispatched.add(job_id)
            try:
                await _semaphore.acquire()
                task = asyncio.create_task(_run_with_semaphore(job_id))
                _active.add(task)
                task.add_done_callback(_active.discard)
            except (asyncio.CancelledError, Exception):
                _dispatched.discard(job_id)
                raise

        await asyncio.sleep(_POLL_INTERVAL)


async def _run_with_semaphore(job_id: str) -> None:
    """Run a single job and release the semaphore when done."""
    try:
        await _process_job_async(job_id)
    finally:
        _dispatched.discard(job_id)
        _semaphore.release()


async def start_worker() -> None:
    """Start one poller and remove stale private work after a restart."""
    global _semaphore, _running, _poll_task
    if _running:
        return
    if _WORK.is_dir():
        for stale in _WORK.glob("job-*"):
            if stale.is_dir() and not stale.is_symlink():
                await asyncio.to_thread(shutil.rmtree, stale, ignore_errors=True)
    _semaphore = asyncio.Semaphore(MAX_CONCURRENT_IMPORTS)
    _running = True
    logger.info(
        "Import worker started (max_concurrent=%d, hard timeout=%ds)",
        MAX_CONCURRENT_IMPORTS,
        IMPORT_TASK_TIMEOUT_SECONDS,
    )
    _poll_task = asyncio.create_task(_poll_loop())


async def stop_worker() -> None:
    """Stop polling, cancel active plugin processes and wait for cleanup."""
    global _running, _poll_task
    _running = False
    if _poll_task:
        _poll_task.cancel()
        await asyncio.gather(_poll_task, return_exceptions=True)
        _poll_task = None
    active = list(_active)
    for task in active:
        task.cancel()
    await asyncio.gather(*active, return_exceptions=True)
    _active.clear()
    _dispatched.clear()
    _job_api_keys.clear()
    logger.info("Import worker stopped")


_MAX_ATTEMPTS = int(os.getenv("LM_MAX_JOB_ATTEMPTS", "3"))


def recover_stale_jobs() -> None:
    """Reset stale jobs that were left in 'processing' state after a crash.

    Called once at startup. Jobs exceeding ``_MAX_ATTEMPTS`` are marked as
    failed instead of being retried.
    """
    db = _get_db()
    try:
        stale = db.query(ImportJob).filter(ImportJob.status == "processing").all()
        for job in stale:
            if job.attempts >= _MAX_ATTEMPTS:
                error_msg = (
                    f"Exceeded max attempts ({_MAX_ATTEMPTS}) — "
                    f"last seen processing when service restarted."
                )
                job.status = "failed"
                job.error_message = error_msg

                item = db.query(ContentItem).filter(ContentItem.id == job.content_item_id).first()
                if item:
                    item.status = "failed"
                    item.error_message = error_msg

                logger.warning("Job %s exceeded max attempts, marked failed", job.id)
            else:
                job.status = "pending"
                logger.info("Job %s reset to pending (attempt %d)", job.id, job.attempts)
        if stale:
            db.commit()
            logger.info("Recovered %d stale jobs", len(stale))
    finally:
        db.close()
