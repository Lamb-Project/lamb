"""Run file cleanup independently of conversion slots and ASGI requests."""

import asyncio
import logging
import time
from contextlib import suppress

from lamb.library.services import file_cleanup

logger = logging.getLogger(__name__)
_task: asyncio.Task | None = None
_stop: asyncio.Event | None = None


async def _run(stop: asyncio.Event) -> None:
    expiry = 0.0
    inspect_content = True
    while not stop.is_set():
        try:
            if time.monotonic() >= expiry:
                await asyncio.to_thread(file_cleanup.expire_receipts)
                expiry = time.monotonic() + 300
            if await asyncio.to_thread(file_cleanup.run_next):
                continue
            if inspect_content:
                inspect_content = False
                await asyncio.to_thread(file_cleanup.report_untracked)
        except Exception:
            logger.exception("Could not process the file cleanup queue")
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), 0.4)


async def start_cleanup() -> None:
    global _stop, _task
    if _task is None:
        _stop = asyncio.Event()
        _task = asyncio.create_task(_run(_stop))


async def stop_cleanup() -> None:
    global _stop, _task
    if _task is not None:
        _stop.set()
        await _task
        _task = _stop = None
