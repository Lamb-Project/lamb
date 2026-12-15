"""Check hard deadlines using real child processes, real files and a real queue."""

import asyncio
import json
import os
import time
import uuid
from pathlib import Path

import pytest
from config import DATA_DIR
from database.connection import get_session_direct
from database.models import ContentItem, ImportJob
from plugins.base import PluginRegistry
from services.import_service import queue_file_import
from services.library_service import create_library
from tasks import worker

SECRET = "private-probe-credential"


@pytest.fixture
def enqueue(tmp_path, monkeypatch):
    tests_path = Path(__file__).parent
    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join(
            [
                str(tests_path.resolve()),
                str((tests_path.parent / "backend").resolve()),
                os.environ.get("PYTHONPATH", ""),
            ]
        ),
    )
    monkeypatch.setattr(PluginRegistry, "_plugins", PluginRegistry._plugins.copy())
    from probe_plugin import ProbePlugin

    PluginRegistry.register(ProbePlugin)
    monkeypatch.setattr(worker, "_POLL_INTERVAL", 0.03)
    lib_id = str(uuid.uuid4())
    with get_session_direct() as db:
        create_library(db, lib_id, "campus", lib_id)

    def put(mode):
        source = tmp_path / (uuid.uuid4().hex + ".txt")
        source.write_text(mode)
        with get_session_direct() as db:
            item, job = queue_file_import(
                db,
                lib_id,
                "campus",
                "Pràctica",
                "probe_import",
                str(source),
                "reading.txt",
                api_keys={"probe": SECRET},
            )
        return job, item, source

    return put


def records(ids):
    with get_session_direct() as db:
        job = db.get(ImportJob, ids[0])
        item = db.get(ContentItem, ids[1])
        return job, item


def running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return not stat.exists() or stat.read_text().split()[2] != "Z"


async def started(ids):
    marker = ids[2].with_suffix(".started")
    async with asyncio.timeout(6):
        while not marker.is_file() or not marker.stat().st_size:
            await asyncio.sleep(0.02)
    return json.loads(marker.read_text())


async def terminal(ids, timeout=9):
    async with asyncio.timeout(timeout):
        while True:
            job, item = records(ids)
            if job.status in ("failed", "completed"):
                return job, item
            await asyncio.sleep(0.025)


async def test_timed_out_work_cannot_publish_after_failure(enqueue, monkeypatch):
    monkeypatch.setattr(worker, "IMPORT_TASK_TIMEOUT_SECONDS", 1)
    ids = enqueue("slow")
    await worker._process_job_async(ids[0])
    assert records(ids)[0].status == "failed"
    await asyncio.sleep(1.6)
    job, item = records(ids)
    assert job.status == item.status == "failed"
    assert not ids[2].with_suffix(".finished").exists()
    assert not Path(item.base_path).exists()
    assert job.completed_at and job.attempts == 1
    assert item.error_message == job.error_message and "timed out" in job.error_message


async def test_stalled_subprocess_and_its_helper_release_the_only_slot(enqueue, monkeypatch):
    monkeypatch.setattr(worker, "IMPORT_TASK_TIMEOUT_SECONDS", 5)
    monkeypatch.setattr(worker, "MAX_CONCURRENT_IMPORTS", 1)
    stalled = enqueue("tree")
    start = time.monotonic()
    await worker.start_worker()
    try:
        info = await started(stalled)
        following = enqueue("quick")
        job, item = await terminal(stalled)
        elapsed = time.monotonic() - start
        assert 4.8 <= elapsed < 9
        assert job.status == item.status == "failed"
        assert job.error_message == item.error_message == "Import timed out after 5 seconds."
        assert json.loads(item.processing_stats) == {"timed_out": True, "timeout_seconds": 5}
        assert not running(info["pid"])
        assert not running(info["helper"])
        second, result = await terminal(following, timeout=4)
        assert second.status == "completed" and result.status == "ready"
        assert second.started_at >= job.completed_at
        assert (Path(result.base_path) / "original/reading.txt").read_text() == "quick"
    finally:
        await worker.stop_worker()


async def test_healthy_job_completes_while_other_slot_is_blocked(enqueue, monkeypatch):
    monkeypatch.setattr(worker, "IMPORT_TASK_TIMEOUT_SECONDS", 5)
    monkeypatch.setattr(worker, "MAX_CONCURRENT_IMPORTS", 2)
    slow = enqueue("blocked")
    await worker.start_worker()
    try:
        await started(slow)
        healthy = enqueue("quick")
        _, item = await terminal(healthy, timeout=4)
        assert item.status == "ready" and records(slow)[0].status == "processing"
        assert (await terminal(slow))[0].status == "failed"
    finally:
        await worker.stop_worker()


async def test_image_metadata_and_keys_across_process_boundary(enqueue):
    ids = enqueue("quick")
    await worker._process_job_async(ids[0])
    info = await started(ids)
    assert info["pid"] != os.getpid() and not running(info["pid"])
    assert info["key_supplied"] and not info["service_token"]
    assert not info["key_on_command_line"] and not info["key_in_env"]
    assert ids[0] not in worker._job_api_keys
    job, item = records(ids)
    assert job.status == "completed" and item.status == "ready"
    assert item.page_count == item.image_count == 1
    assert json.loads(item.processing_stats) == {"pages": 1}
    assert json.loads(item.source_ref)["original_filename"] == "reading.txt"
    assert json.loads(item.metadata_)["original_filename"] == "reading.txt"
    assert Path(item.full_markdown_path).read_text() == "Teaching notes"
    with get_session_direct() as db:
        [image] = db.get(ContentItem, ids[1]).images
        assert (Path(item.base_path) / image.image_path).read_bytes() == b"test-image"
        assert image.page_number == 1 and image.llm_description == "a test image"
    assert not ids[2].exists()


@pytest.mark.parametrize("mode", ["raise", "exit"])
async def test_child_failure_is_terminal_and_does_not_expose_keys(enqueue, mode, caplog):
    ids = enqueue(mode)
    await worker._process_job_async(ids[0])
    job, item = records(ids)
    assert job.status == item.status == "failed"
    assert job.error_message == item.error_message and job.completed_at
    assert not Path(item.base_path).exists()
    assert ids[0] not in worker._job_api_keys
    assert SECRET not in job.error_message + caplog.text
    for file in DATA_DIR.rglob("*"):
        if file.is_file():
            assert SECRET.encode() not in file.read_bytes()


async def test_delete_while_import_runs_cannot_restore_an_item(enqueue):
    from services.content_service import delete_content_item

    ids = enqueue("slow")
    task = asyncio.create_task(worker._process_job_async(ids[0]))
    await started(ids)
    job, item = records(ids)
    with get_session_direct() as db:
        assert delete_content_item(db, item.organization_id, item.library_id, item.id)
    await task
    after, absent = records(ids)
    assert absent is None and (after is None or after.status == "failed")
    assert not Path(item.base_path).exists()


async def test_stop_reaps_process_and_next_start_recovers(enqueue):
    ids = enqueue("blocked")
    await worker.start_worker()
    try:
        info = await started(ids)
    finally:
        await worker.stop_worker()
    assert not running(info["pid"]) and not worker.is_worker_running()
    assert not worker._dispatched and not worker._active
    assert not list(worker._WORK.iterdir())
    job, item = records(ids)
    assert job.status == "processing" and not Path(item.base_path).exists()
    worker.recover_stale_jobs()
    assert records(ids)[0].status == "pending"
    ids[2].write_text("quick")
    worker.store_api_keys(ids[0], {"probe": SECRET})
    await worker._process_job_async(ids[0])
    assert records(ids)[0].attempts == 2 and records(ids)[1].status == "ready"


async def test_status_endpoint_includes_the_timeout(enqueue, client, monkeypatch):
    from conftest import AUTH_HEADERS

    monkeypatch.setattr(worker, "IMPORT_TASK_TIMEOUT_SECONDS", 1)
    ids = enqueue("blocked")
    job, item = await terminal(ids)
    response = await client.get(
        f"/libraries/{job.library_id}/items/{item.id}/status", headers=AUTH_HEADERS
    )
    assert response.status_code == 200
    assert response.json() == {
        "status": "failed",
        "item_id": item.id,
        "error_message": job.error_message,
        "processing_stats": {"timed_out": True, "timeout_seconds": 1},
    }


async def test_queued_work_deleted_before_pickup_never_invokes_plugin(enqueue):
    from services.content_service import delete_content_item

    ids = enqueue("quick")
    _, item = records(ids)
    with get_session_direct() as db:
        assert delete_content_item(db, item.organization_id, item.library_id, item.id)
    await worker._process_job_async(ids[0])
    assert ids[0] not in worker._job_api_keys
    assert not ids[2].with_suffix(".started").exists()
    assert not Path(item.base_path).exists()


async def test_repeated_delivery_of_completed_job_never_replaces_content(enqueue):
    ids = enqueue("quick")
    await worker._process_job_async(ids[0])
    job, item = records(ids)
    assert job.status == "completed" and item.status == "ready"
    marker = ids[2].with_suffix(".started")
    marker.unlink()
    await worker._process_job_async(ids[0])
    assert records(ids)[0].attempts == 1 and not marker.exists()
    assert Path(item.full_markdown_path).read_text() == "Teaching notes"


@pytest.mark.slow
async def test_repeated_timeouts_do_not_leak_descriptors_or_staging_files(enqueue, monkeypatch):
    monkeypatch.setattr(worker, "IMPORT_TASK_TIMEOUT_SECONDS", 1)
    fds = Path("/proc/self/fd")
    rss = Path("/proc/self/status")

    def memory_kib():
        if not rss.exists():
            return 0
        return int(
            next(
                line.split()[1]
                for line in rss.read_text().splitlines()
                if line.startswith("VmRSS:")
            )
        )

    warmup = enqueue("quick")
    await worker._process_job_async(warmup[0])
    before = len(list(fds.iterdir())) if fds.exists() else None
    initial = memory_kib()
    for _ in range(8):
        ids = enqueue("blocked")
        await worker._process_job_async(ids[0])
        assert records(ids)[0].status == "failed"
        assert not running((await started(ids))["pid"])
        assert not list(worker._WORK.iterdir())
    if before is not None:
        assert len(list(fds.iterdir())) <= before + 2
    assert memory_kib() < initial + 16 * 1024
    healthy = enqueue("quick")
    await worker._process_job_async(healthy[0])
    assert records(healthy)[1].status == "ready"
