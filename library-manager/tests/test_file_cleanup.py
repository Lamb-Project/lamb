"""Library and item cleanup must survive interrupted filesystem operations."""

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from config import CONTENT_DIR
from conftest import AUTH_HEADERS
from database.connection import get_session_direct
from database.models import ContentItem, Library
from services import file_cleanup
from services.library_service import create_library


def make_content(*, size=1, files=1):
    library = str(uuid.uuid4())
    item = str(uuid.uuid4())
    folder = CONTENT_DIR / "org-test" / library / item
    folder.mkdir(parents=True)
    with (folder / "reading").open("wb") as file:
        file.truncate(size)
    for i in range(files - 1):
        (folder / f"note-{i}").write_text("one")
    with get_session_direct() as db:
        create_library(db, library, "org-test", library)
        db.add(
            ContentItem(
                id=item,
                organization_id="org-test",
                library_id=library,
                title="Reading",
                source_type="file",
                file_size=size,
                base_path=str(folder),
                page_count=1,
                permalink_base=f"/docs/org-test/{library}/{item}",
                import_plugin="simple_import",
                status="ready",
            )
        )
        db.commit()
    return library, item, folder


async def wait_for_cleanup(client, ticket):
    async with asyncio.timeout(12):
        while True:
            result = await client.get(f"/libraries/cleanup/{ticket}", headers=AUTH_HEADERS)
            assert result.status_code == 200
            if result.json()["status"] == "complete":
                return
            await asyncio.sleep(0.05)


@pytest.mark.parametrize("kind", ["library", "item"])
async def test_large_delete_returns_before_disk_io(client, monkeypatch, caplog, kind):
    library, item, folder = make_content(size=5 * 1024**3, files=1001)
    target = folder.parent if kind == "library" else folder
    endpoint = f"/libraries/{library}" + ("" if kind == "library" else f"/items/{item}")
    original = shutil.rmtree
    started, release = threading.Event(), threading.Event()

    def pause(path, *args, **kwargs):
        if Path(path) == target:
            started.set()
            release.wait(2)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", pause)
    caplog.set_level(logging.INFO)
    try:
        start = time.monotonic()
        result = await client.delete(endpoint, headers=AUTH_HEADERS)
        elapsed = time.monotonic() - start
        assert elapsed < 0.5, f"delete took {elapsed:.3f}s"
        assert result.status_code == 202
        ticket = result.json()["cleanup_id"]
        assert result.json()["cleanup_status"] == "pending"
        assert (await client.get(endpoint, headers=AUTH_HEADERS)).status_code == 404
        assert await asyncio.to_thread(started.wait, 1.5)
        assert target.exists()
        with get_session_direct() as db:
            assert db.get(ContentItem, item) is None
            if kind == "library":
                assert db.get(Library, library) is None
        again = await client.delete(endpoint, headers=AUTH_HEADERS)
        assert again.status_code == 202 and again.json()["cleanup_id"] == ticket
        pending = await client.get(f"/libraries/cleanup/{ticket}", headers=AUTH_HEADERS)
        assert pending.json() == {"status": "pending"}
        assert (await client.get(f"/libraries/cleanup/{ticket}")).status_code in (401, 403)
        if kind == "library":
            same = await client.post(
                "/libraries",
                headers=AUTH_HEADERS,
                json={"id": library, "organization_id": "org-test", "name": "New course"},
            )
            assert same.status_code == 409
        print(kind, f"5 GiB sparse plus 1000 small files returned in {elapsed * 1000:.1f} ms")
    finally:
        release.set()
    await wait_for_cleanup(client, ticket)
    assert not target.exists()
    assert f"Requested file cleanup {ticket}" in caplog.text
    assert f"Completed file cleanup {ticket}" in caplog.text


async def test_small_item_still_finishes_before_the_response(client):
    library, item, folder = make_content()
    result = await client.delete(f"/libraries/{library}/items/{item}", headers=AUTH_HEADERS)
    assert result.status_code == 200 and result.json()["cleanup_status"] == "complete"
    assert not folder.exists()
    assert (await client.get(f"/libraries/{library}", headers=AUTH_HEADERS)).status_code == 200


def test_process_restart_finishes_partial_tree(tmp_path):
    """Abruptly exit a separate worker during recursive removal, then restart."""
    common = """
import asyncio
import os
import shutil
from config import CONTENT_DIR, DATA_DIR, ensure_directories
from database.connection import get_session_direct, init_db
from database.models import FileCleanup, Library
from services.library_service import create_library, delete_library
from tasks.cleanup import start_cleanup, stop_cleanup

ensure_directories()
init_db()
folder = CONTENT_DIR / "org" / "old-library"
"""
    first = """
folder.mkdir(parents=True)
(folder / "removed").write_text("one")
(folder / "remaining").write_text("two")
with get_session_direct() as db:
    create_library(db, "old-library", "org", "Old course")
    receipt = delete_library(db, "old-library")
    (DATA_DIR / "ticket").write_text(receipt.id)
def interrupted(target):
    assert target == folder
    (folder / "removed").unlink()
    os._exit(37)
shutil.rmtree = interrupted
async def run():
    await start_cleanup()
    await asyncio.sleep(5)
    raise AssertionError("Cleanup never started")
asyncio.run(run())
"""
    again = """
ticket = (DATA_DIR / "ticket").read_text()
async def run():
    await start_cleanup()
    async with asyncio.timeout(5):
        while True:
            with get_session_direct() as db:
                assert db.get(Library, "old-library") is None
                task = db.get(FileCleanup, ticket)
                if task.completed_at:
                    assert task.library_id is None and task.organization_id is None
                    assert not folder.exists()
                    break
            await asyncio.sleep(.05)
    await stop_cleanup()
asyncio.run(run())
"""
    backend = Path(__file__).resolve().parents[1] / "backend"
    for script, code in [(first, 37), (again, 0)]:
        result = subprocess.run(
            [sys.executable, "-c", common + script],
            cwd=tmp_path,
            env={**os.environ, "DATA_DIR": str(tmp_path), "PYTHONPATH": str(backend)},
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert result.returncode == code, result.stderr
        if code:
            folder = tmp_path / "content/org/old-library"
            assert (folder / "remaining").is_file() and not (folder / "removed").exists()


async def test_failed_cleaner_retries_and_erases_target_identifiers(client, monkeypatch):
    from database.models import FileCleanup

    library, item, folder = make_content()
    original = shutil.rmtree
    calls = []

    def interrupted(path, *args, **kwargs):
        if path == folder:
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError("fixture")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", interrupted)
    result = await client.delete(f"/libraries/{library}/items/{item}", headers=AUTH_HEADERS)
    assert result.status_code == 202
    ticket = result.json()["cleanup_id"]
    assert folder.exists()
    status = await client.get(f"/libraries/cleanup/{ticket}", headers=AUTH_HEADERS)
    assert status.json() == {"status": "retrying"}
    await wait_for_cleanup(client, ticket)
    assert not folder.exists() and len(calls) == 2
    with get_session_direct() as db:
        task = db.get(FileCleanup, ticket)
        assert task.completed_at and task.attempts == 1
        assert task.library_id is task.item_id is task.organization_id is task.uploads is None
        task.completed_at = datetime.now(UTC) - timedelta(hours=2)
        db.commit()
    file_cleanup.expire_receipts()
    assert (
        await client.get(f"/libraries/cleanup/{ticket}", headers=AUTH_HEADERS)
    ).status_code == 404


def test_recovery_handles_already_removed_directory():
    library, _, folder = make_content()
    with get_session_direct() as db:
        receipt = file_cleanup.remove(db, library)
    assert receipt and not receipt.complete
    shutil.rmtree(folder.parent)
    assert file_cleanup.finish(receipt.id)
    assert file_cleanup.finish(receipt.id)


def test_failed_queue_insert_preserves_library_and_files():
    from database.models import FileCleanup
    from sqlalchemy import event

    library, item, folder = make_content()

    def fail(*_args):
        raise OSError("test interrupted commit")

    event.listen(FileCleanup, "before_insert", fail)
    try:
        with get_session_direct() as db, pytest.raises(OSError):
            file_cleanup.remove(db, library)
    finally:
        event.remove(FileCleanup, "before_insert", fail)
    with get_session_direct() as db:
        assert db.get(Library, library) and db.get(ContentItem, item)
        assert folder.is_dir()


def test_restore_never_deletes_replacement_or_foreign_directory(tmp_path):
    library, _, folder = make_content()
    with get_session_direct() as db:
        receipt = file_cleanup.remove(db, library)
    # A restored row bypasses the normal service check. The worker must stop.
    with get_session_direct() as db:
        db.add(Library(id=library, organization_id="org-test", name=library))
        db.commit()
    assert not file_cleanup.finish(receipt.id)
    assert folder.exists()
    with get_session_direct() as db:
        db.delete(db.get(Library, library))
        db.commit()
    real = folder.parent.with_name(library + "-held")
    folder.parent.rename(real)
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "owned").write_text("preserve")
    folder.parent.symlink_to(foreign, target_is_directory=True)
    try:
        assert not file_cleanup.finish(receipt.id)
        assert (foreign / "owned").read_text() == "preserve"
    finally:
        folder.parent.unlink()
        real.rename(folder.parent)
    assert file_cleanup.finish(receipt.id)


def test_removed_upload_drops_keys_and_own_temporary_source():
    from services.import_service import queue_file_import
    from tasks import worker

    library, _, _ = make_content()
    uploads = file_cleanup._UPLOADS
    uploads.mkdir(exist_ok=True)
    source = uploads / (uuid.uuid4().hex + "_notes.txt")
    source.write_text("test")
    with get_session_direct() as db:
        _, job = queue_file_import(
            db,
            library,
            "org-test",
            "Notes",
            "simple_import",
            str(source),
            "notes.txt",
            api_keys={"dummy": "discard"},
        )
        assert job in worker._job_api_keys
        receipt = file_cleanup.remove(db, library)
    assert job not in worker._job_api_keys and file_cleanup.finish(receipt.id)
    assert not source.exists()


def test_legacy_orphan_is_reported_without_erasing_unknown_data(tmp_path, monkeypatch, caplog):
    content = tmp_path / "content"
    orphan = content / "org-test" / "old-library" / "untracked"
    orphan.mkdir(parents=True)
    (orphan / "reading.txt").write_text("keep until verified")
    monkeypatch.setattr(file_cleanup, "CONTENT_DIR", content)
    assert file_cleanup.report_untracked() == 1
    assert "Preserved for storage review" in caplog.text
    assert (orphan / "reading.txt").exists()
