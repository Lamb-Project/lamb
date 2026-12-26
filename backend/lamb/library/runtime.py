"""Start and stop the Library with LAMB. A Library failure leaves the rest of LAMB running."""
import asyncio
import logging
from contextlib import suppress

from lamb.knowledge import worker as knowledge
from lamb.library import plugins, settings, summaries
from lamb.library.database.connection import init_db, lock_directory
from lamb.library.services.uploads import purge_stale_uploads
from lamb.library.tasks.cleanup import start_cleanup, stop_cleanup
from lamb.library.tasks.worker import recover_stale_jobs, start_worker, stop_worker

logger = logging.getLogger(__name__)
_RETRY_SECONDS = 5
_task: asyncio.Task | None = None
_stop: asyncio.Event | None = None


def ready() -> bool:
    """Whether the Library opened its storage when LAMB started."""
    return _task is not None


def _prepare() -> None:
    settings.ensure_directories()
    init_db()
    plugins.discover()


async def _run_jobs(stop: asyncio.Event) -> None:
    """With several LAMB workers, one converts. Another takes over when that one ends."""
    while not stop.is_set():
        try:
            lock = await asyncio.to_thread(lock_directory)
        except RuntimeError:
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), _RETRY_SECONDS)
            continue
        try:
            await asyncio.to_thread(purge_stale_uploads)
            await asyncio.to_thread(recover_stale_jobs)
            await start_worker()
            await start_cleanup()
            await knowledge.start()
            await summaries.start()
            await stop.wait()
        except Exception:
            logger.exception("The Library import queue stopped. Retrying")
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), _RETRY_SECONDS)
        finally:
            await summaries.stop()
            await knowledge.stop()
            await stop_worker()
            await stop_cleanup()
            lock.close()


async def start() -> None:
    global _stop, _task
    if _task is not None:
        return
    try:
        await asyncio.to_thread(_prepare)
    except Exception:
        logger.exception("The Library could not open its storage. Libraries stay unavailable until LAMB restarts")
        return
    _stop = asyncio.Event()
    _task = asyncio.create_task(_run_jobs(_stop), name="library_imports")


async def stop() -> None:
    global _stop, _task
    if _task is None:
        return
    _stop.set()
    await _task
    _task = _stop = None
