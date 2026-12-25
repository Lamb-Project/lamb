"""One worker for an approved review. Credentials never enter the saved job."""
import asyncio
import fcntl
import os

from .imports import store_for_runtime


_tasks = set()


def stop_path(storage, batch_id):
    return storage.path('reviews', batch_id).with_suffix('.stop')


def request_stop(runtime, ticket):
    batch_id = ticket['review']['review_id']
    flag = stop_path(store_for_runtime(runtime), batch_id)
    fd = os.open(flag, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    return {'batch_id': batch_id, 'stopping': True,
            'next_command': 'moodle folder status ' + batch_id}


async def _work(prepared, http, runtime, owner, bridge):
    from .folders import transfer
    from lamb.aac.liteshell.http_client import AsyncLambClient

    storage = prepared.store
    batch_id = prepared.ticket['review']['review_id']
    flag = stop_path(storage, batch_id)
    path = storage.path('reviews', batch_id).with_suffix('.worker')
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('This approved import is already in progress') from None
        if prepared.resume_binding is not None:
            flag.unlink(missing_ok=True)
        client = http.for_worker() if isinstance(http, AsyncLambClient) else http
        try:
            return await transfer(prepared, client, runtime, owner, bridge, flag.exists)
        finally:
            if client is not http:
                await client.close()


REPLY_SECONDS = 15


async def run_batch(prepared, http, runtime, owner, emit):
    """Await the final receipt for plans. A disconnected transport cannot cancel delivery."""
    async def progress(event):
        if emit is not None:
            try:
                await asyncio.wait_for(emit(event), timeout=1)
            except Exception:
                pass  # The job does not depend on a connected browser.

    task = asyncio.create_task(_work(prepared, http, runtime, owner, progress))
    _tasks.add(task)
    def finished(done):
        _tasks.discard(done)
        if not done.cancelled():
            done.exception()  # A disconnected caller can revisit the persisted file receipts.
    task.add_done_callback(finished)
    try:
        if getattr(runtime, 'document_endpoint', False):
            # Return a durable batch handle before the terminal HTTP timeout.
            ready, _ = await asyncio.wait({task}, timeout=REPLY_SECONDS)
            if not ready:
                review = prepared.ticket['review']
                batch_id = review['review_id']
                return {'batch_id': batch_id, 'status': 'running', 'source': review['source'],
                        'next_command': 'moodle folder status ' + batch_id}
        return await asyncio.shield(task)
    finally:
        emit = None
