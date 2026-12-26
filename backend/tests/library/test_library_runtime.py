"""The Library starts and stops with LAMB, shares one queue and keeps an earlier installation's files."""
import asyncio
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from lamb.library import provider_keys, runtime
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ContentItem, ImportJob
from lamb.library.services import uploads
from lamb.library.services.import_service import queue_import
from lamb.library.services.library_service import create_library

BACKEND = Path(__file__).resolve().parents[2]


def queued(source_path, name="notes.txt"):
    library = str(uuid.uuid4())
    with get_session_direct() as db:
        create_library(db, library, "org-test", library)
        item, job, *_ = queue_import(db, library, "org-test", "Notes", "simple_import", "file",
                                    file_path=source_path, original_filename=name).values()
    return library, item, job


async def status(item):
    async with asyncio.timeout(15):
        while True:
            with get_session_direct() as db:
                found = db.get(ContentItem, item)
                if found.status in ("ready", "failed"):
                    return found
            await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_broken_storage_does_not_stop_lamb(monkeypatch, caplog):
    def broken():
        raise RuntimeError("Unexpected Library Manager schema")

    monkeypatch.setattr(runtime, "_prepare", broken)
    await runtime.start()
    assert not runtime.ready() and "Libraries stay unavailable" in caplog.text
    await runtime.stop()


@pytest.mark.asyncio
async def test_upgraded_installation_finishes_a_job_queued_by_the_old_container(monkeypatch):
    """The old service saved /app/data/tmp-uploads/... LAMB mounts the same volume elsewhere."""
    uploads.UPLOAD_DIR.mkdir(exist_ok=True)
    name = uuid.uuid4().hex + "_notes.txt"
    upload = uploads.UPLOAD_DIR / name
    upload.write_text("Teaching notes")
    # Older than the two hours after which an abandoned upload is removed.
    old = time.time() - 5 * 60 * 60
    os.utime(upload, (old, old))
    _, item, job = queued(f"/app/data/tmp-uploads/{name}")
    with get_session_direct() as db:
        found = db.get(ImportJob, job)
        found.status, found.attempts = "processing", 1
        db.commit()
    await runtime.start()
    try:
        found = await status(item)
    finally:
        await runtime.stop()
    assert found.status == "ready", found.error_message
    assert (Path(found.base_path) / "original/notes.txt").read_text() == "Teaching notes"
    assert not upload.exists()


@pytest.mark.asyncio
async def test_status_and_the_plugin_list_tell_when_the_library_is_closed(monkeypatch):
    import main
    from lamb.library import operations
    from lamb.library.database import connection

    assert await main.get_api_status() == {"status": True, "library": False}
    await runtime.start()
    try:
        assert await main.get_api_status() == {"status": True, "library": True}
    finally:
        await runtime.stop()
    assert operations.list_plugins()["plugins"]
    monkeypatch.setattr(connection, "_SessionLocal", None)
    with pytest.raises(RuntimeError):
        operations.list_plugins()


def test_abandoned_uploads_are_removed_and_waiting_ones_kept():
    uploads.UPLOAD_DIR.mkdir(exist_ok=True)
    waiting, abandoned, recent = (uploads.UPLOAD_DIR / f"{uuid.uuid4().hex}_{n}.txt" for n in "war")
    for path in (waiting, abandoned, recent):
        path.write_text("text")
    old = time.time() - 5 * 60 * 60
    for path in (waiting, abandoned):
        os.utime(path, (old, old))
    queued(str(waiting))
    uploads.purge_stale_uploads()
    assert waiting.exists() and recent.exists() and not abandoned.exists()


def test_two_lamb_workers_share_one_queue_and_the_second_takes_over(tmp_path):
    code = """
import asyncio, sys, time
from pathlib import Path
from lamb.library import runtime
from lamb.library.tasks import worker
runtime._RETRY_SECONDS = .1
name, stop = sys.argv[1], Path(sys.argv[2])
async def run():
    await runtime.start()
    seen = False
    limit = time.monotonic() + 30
    while time.monotonic() < limit and not (stop / name).exists():
        if worker.is_worker_running() and not seen:
            seen = True
            (stop / (name + '-converts')).touch()
        (stop / (name + '-up')).touch()
        await asyncio.sleep(.05)
    await runtime.stop()
asyncio.run(run())
"""
    env = {**os.environ, "LAMB_LIBRARY_PATH": str(tmp_path / "store"),
           "PYTHONPATH": str(BACKEND)}
    (tmp_path / "store").mkdir()
    pair = {name: subprocess.Popen([sys.executable, "-c", code, name, str(tmp_path)], env=env) for name in "ab"}

    def wait(check):
        limit = time.monotonic() + 25
        while not check():
            assert time.monotonic() < limit and all(p.poll() in (None, 0) for p in pair.values())
            time.sleep(0.05)

    try:
        wait(lambda: all((tmp_path / f"{n}-up").exists() for n in "ab") and list(tmp_path.glob("*-converts")))
        time.sleep(0.5)
        [first] = list(tmp_path.glob("*-converts"))
        name = first.name[0]
        other = "b" if name == "a" else "a"
        (tmp_path / name).touch()
        assert pair[name].wait(15) == 0
        wait((tmp_path / f"{other}-converts").exists)
        (tmp_path / other).touch()
        assert pair[other].wait(15) == 0
    finally:
        for process in pair.values():
            if process.poll() is None:
                process.kill()
                process.wait()


def test_a_job_gets_only_the_keys_its_plugin_declares(monkeypatch):
    saved = {"firecrawl_key": "f", "firecrawl_url": "https://crawl.invalid", "openai_vision": "v"}
    organization = {"config": {"setups": {"default": {"library": {
        "server_url": "http://old.invalid", "api_token": "old", "external_service_keys": saved}}}}}

    class Store:
        def get_organization_by_id(self, number):
            return organization if number == 7 else None

    monkeypatch.setattr("lamb.database_manager.LambDatabaseManager", Store)
    assert provider_keys.for_import("7", []) == {}
    assert provider_keys.for_import("7", ["firecrawl"]) == {
        "firecrawl_key": "f", "firecrawl_url": "https://crawl.invalid"}
    assert provider_keys.for_import("7", ["openai_vision"]) == {"openai_vision": "v"}
    assert provider_keys.for_import("8", ["firecrawl"]) == {}
