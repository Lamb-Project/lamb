"""Process persistent imports with one killable plugin process per worker slot."""

import asyncio
import json
import logging
import os
import shutil
import signal
import stat
import sys
import tempfile
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from lamb.library import provider_keys
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ContentItem, ImportJob
from lamb.library.plugins.base import SOURCE_PROBLEMS, PluginRegistry, SourceProblem
from lamb.library.services import uploads
from lamb.library.services.import_service import publish_import
from lamb.library.services.item_writer import sanitize_filename
from lamb.library.settings import (
    DATA_DIR,
    IMPORT_TASK_TIMEOUT_SECONDS,
    MAX_CONCURRENT_IMPORTS,
    MAX_JOB_ATTEMPTS,
    converter_id,
)

logger = logging.getLogger(__name__)

_semaphore: asyncio.Semaphore | None = None
_poll_task: asyncio.Task | None = None
_active: set[asyncio.Task] = set()
_WORK = DATA_DIR / ".import-work"
_running = False

# How often (seconds) the worker checks for new pending jobs.
_POLL_INTERVAL = 2.0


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
            "source": job.source_url,
            "file": job.source_path,
            "filename": item.original_filename,
            "item": item.id,
            "organization": job.organization_id,
            "library": job.library_id,
            "title": job.title,
        }


def _fail(job_id: str, message: str, *, timed_out: bool = False, problem: str | None = None) -> None:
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
            elif problem:
                item.processing_stats = json.dumps({"problem": problem})
        db.commit()


def _stage(request: dict, source: Path | None) -> Path:
    """A folder the converter may write to, outside LAMB's data, with its own copy of the upload."""
    stage = Path(tempfile.mkdtemp(prefix="lamb-import-"))
    try:
        if source is not None:
            folder = stage / "source"
            folder.mkdir()
            copy = folder / sanitize_filename(request["filename"] or source.name)
            shutil.copyfile(source, copy)
            request["source"] = str(copy)
        user = converter_id()
        if user is not None:
            for path in (*stage.rglob("*"), stage):
                os.chown(path, user, user)
        request["user"] = user
        request["stage"] = str(stage)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return stage


def _collect(stage: Path, prepared: Path) -> None:
    """Take the finished result back. Accept plain files only: a link could name LAMB's own files."""
    if converter_id() is not None:
        os.chown(stage, 0, 0)
    for path in (stage / "summary.json", stage / "item", *(stage / "item").rglob("*")):
        info = path.lstat()
        if not (stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
            raise ValueError("The converter returned something other than files")
    if (stage / "item" / "original").exists():
        raise ValueError("A converter cannot supply the original")
    shutil.copytree(stage / "item", prepared / "item", symlinks=True)
    shutil.copyfile(stage / "summary.json", prepared / "summary.json", follow_symlinks=False)


# The converter sees nothing else of LAMB's environment.
_ENVIRONMENT = frozenset((
    "PATH", "PYTHONPATH", "LANG", "LC_ALL", "TZ", "PYTHONDONTWRITEBYTECODE",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
))


async def _run_plugin(request: dict, stage: Path) -> None:
    """Bound a fresh process group, including any external conversion helpers."""
    request["module"] = PluginRegistry.plugin_module(request["plugin"])
    payload = json.dumps(request).encode()
    env = {name: value for name, value in os.environ.items()
           if name in _ENVIRONMENT or name.startswith("PLUGIN_")}
    backend = str(Path(__file__).resolve().parents[3])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (backend, env.get("PYTHONPATH"))))
    env["TMPDIR"] = env["HOME"] = str(stage)
    # Keys travel only over a one-way pipe. Plugin output and exception text
    # can include private material, so neither is forwarded to service logs.
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "lamb.library.tasks.plugin_process",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=stage,
        env=env,
        start_new_session=True,
    )
    try:
        await asyncio.wait_for(proc.communicate(payload), timeout=IMPORT_TASK_TIMEOUT_SECONDS)
        problem = next((code for code, (number, _) in SOURCE_PROBLEMS.items() if number == proc.returncode), None)
        if problem:
            raise SourceProblem(problem)
        if proc.returncode:
            raise RuntimeError("Plugin process failed")
    finally:
        # A plugin may have launched a converter of its own. Always stop the
        # whole private session, even on service shutdown, and reap our child
        # before reusing its slot.
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()


async def _finish(work: asyncio.Task):
    """Wait for work that cannot be interrupted. Pass a stop request on afterwards."""
    stopped = None
    while not work.done():
        try:
            await asyncio.shield(work)
        except asyncio.CancelledError as request:
            if work.cancelled():
                raise
            stopped = request
        except Exception:
            break
    return work, stopped


def _discard(stage: Path) -> None:
    """Delete the document's working copy. A helper that is still ending can add a file meanwhile."""
    for _ in range(50):
        shutil.rmtree(stage, ignore_errors=True)
        if not stage.exists():
            return
        time.sleep(0.1)
    logger.warning("Could not remove the working folder %s", stage)


def _publish(job_id: str, stage: Path, source: Path | None) -> None:
    _WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    # On the Library's own disk, so that the last step is a rename.
    prepared = Path(tempfile.mkdtemp(dir=_WORK, prefix="job-"))
    try:
        _collect(stage, prepared)
        with _get_db() as db:
            publish_import(db, job_id, prepared, source)
    finally:
        shutil.rmtree(prepared, ignore_errors=True)


async def _process_job_async(job_id: str) -> None:
    stage = None
    try:
        request = await asyncio.to_thread(_claim, job_id)
        if request is None:
            return
        source = uploads.locate(request["file"]) if request["file"] else None
        request["api_keys"] = await asyncio.to_thread(
            provider_keys.for_import, request["organization"], PluginRegistry.required_keys(request["plugin"]))
        staging, stopped = await _finish(asyncio.create_task(asyncio.to_thread(_stage, request, source)))
        stage = staging.result()
        if stopped:
            raise stopped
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
        except SourceProblem as problem:
            _fail(job_id, str(problem), problem=problem.code)
            return
        # Defer cancellation during the short final rename + database commit.
        # Only plugin execution runs in the killable subprocess.
        publication, stopped = await _finish(
            asyncio.create_task(asyncio.to_thread(_publish, job_id, stage, source)))
        publication.result()
        if stopped:
            raise stopped
    except Exception as exc:
        logger.error("Job %s failed (%s)", job_id, type(exc).__name__)
        _fail(job_id, "Import failed. Check the source file and plugin settings.")
    finally:
        if stage:
            await _finish(asyncio.create_task(asyncio.to_thread(_discard, stage)))


_dispatched: set[str] = set()


async def _poll_loop() -> None:
    """Continuously poll for pending jobs and dispatch them.

    Each pending job is dispatched as an ``asyncio.Task`` guarded by
    the semaphore, so at most ``MAX_CONCURRENT_IMPORTS`` jobs run
    concurrently. The ``_dispatched`` set prevents the same job from
    being dispatched twice between poll cycles.
    """
    while _running:
        try:
            job_ids = [job for job in await asyncio.to_thread(_pending) if job not in _dispatched]
        except Exception:
            # A busy database must not end the queue for good.
            logger.exception("Could not read the import queue")
            job_ids = []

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


def _pending() -> list[str]:
    with _get_db() as db:
        return list(db.scalars(
            select(ImportJob.id)
            .where(ImportJob.status == "pending")
            .order_by(ImportJob.created_at.asc())
            .limit(MAX_CONCURRENT_IMPORTS)
        ))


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
    if converter_id() is not None:
        # Copies left by a crash. Only the queue owner in LAMB's own container gets here.
        for stale in Path(tempfile.gettempdir()).glob("lamb-import-*"):
            if not stale.is_symlink() and stale.lstat().st_uid in (0, converter_id()):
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
    logger.info("Import worker stopped")


def recover_stale_jobs() -> None:
    """Reset stale jobs that were left in 'processing' state after a crash.

    Called once at startup. Jobs exceeding ``MAX_JOB_ATTEMPTS`` are marked as
    failed instead of being retried.
    """
    db = _get_db()
    try:
        stale = db.query(ImportJob).filter(ImportJob.status == "processing").all()
        for job in stale:
            if job.attempts >= MAX_JOB_ATTEMPTS:
                error_msg = (
                    f"Exceeded max attempts ({MAX_JOB_ATTEMPTS}) — "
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
