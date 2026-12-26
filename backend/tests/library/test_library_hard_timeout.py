"""Check hard deadlines using real child processes, real files and a real queue."""

import asyncio
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections import namedtuple
from pathlib import Path

import pytest
from lamb.data_path import configured_root
from lamb.library import provider_keys, settings
from lamb.library.settings import DATA_DIR
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ContentItem, ImportJob
from lamb.library.plugins.base import PluginRegistry
from lamb.library.services.import_service import queue_import
from lamb.library.services.library_service import create_library
from lamb.library.tasks import worker

SECRET = "private-probe-credential"
Probe = namedtuple("Probe", "job item source report")


@pytest.fixture
def enqueue(tmp_path, monkeypatch):
    # Reports from the converter, which may run as another user.
    reports = Path(tempfile.mkdtemp(prefix="probe-"))
    reports.chmod(0o777)
    private = [str(configured_root() / f"private-{uuid.uuid4().hex}.txt"), str(settings.DB_PATH), str(tmp_path / "secret.txt")]
    for name in (private[0], private[2]):
        Path(name).write_text("private")
        Path(name).chmod(0o644)
    settings.ensure_directories()
    monkeypatch.setenv("PLUGIN_PROBE_REPORTS", str(reports))
    monkeypatch.setenv("PLUGIN_PROBE_PATHS", json.dumps(private[:2]))
    monkeypatch.setattr(PluginRegistry, "_plugins", PluginRegistry._plugins.copy())
    from probe_plugin import ProbePlugin

    PluginRegistry.register(ProbePlugin)
    monkeypatch.setattr(worker, "_POLL_INTERVAL", 0.03)
    monkeypatch.setattr(provider_keys, "for_import", lambda organization, required: (
        {"probe": SECRET} if (organization, required) == ("campus", ["probe"]) else {}))
    lib_id = str(uuid.uuid4())
    with get_session_direct() as db:
        create_library(db, lib_id, "campus", lib_id)

    def put(mode):
        name = uuid.uuid4().hex
        # The user's name for the file is not the name LAMB gives its copy.
        source = tmp_path / f"upload-{uuid.uuid4().hex}.txt"
        source.write_text(mode)
        source.chmod(0o600)
        with get_session_direct() as db:
            item, job, *_ = queue_import(db, lib_id, "campus", "Pràctica", "probe_import", "file",
                                        file_path=str(source), original_filename=f"{name}.txt").values()
        return Probe(job, item, source, reports / name)

    yield put
    shutil.rmtree(reports)
    Path(private[0]).unlink()


def records(ids):
    with get_session_direct() as db:
        job = db.get(ImportJob, ids[0])
        item = db.get(ContentItem, ids[1])
        return job, item


def leftovers():
    work = list(worker._WORK.iterdir()) if worker._WORK.is_dir() else []
    return work + list(Path(tempfile.gettempdir()).glob("lamb-import-*"))


def running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return not stat.exists() or stat.read_text().split()[2] != "Z"


async def started(ids):
    marker = ids.report.with_suffix(".started")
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


@pytest.mark.asyncio
async def test_timed_out_work_cannot_publish_after_failure(enqueue, monkeypatch):
    monkeypatch.setattr(worker, "IMPORT_TASK_TIMEOUT_SECONDS", 1)
    ids = enqueue("slow")
    await worker._process_job_async(ids[0])
    assert records(ids)[0].status == "failed"
    await asyncio.sleep(1.6)
    job, item = records(ids)
    assert job.status == item.status == "failed"
    assert not ids.report.with_suffix(".finished").exists()
    assert not Path(item.base_path).exists()
    assert job.completed_at and job.attempts == 1
    assert item.error_message == job.error_message and "timed out" in job.error_message


@pytest.mark.asyncio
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
        assert next((Path(result.base_path) / "original").iterdir()).read_text() == "quick"
    finally:
        await worker.stop_worker()


@pytest.mark.asyncio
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


@pytest.mark.asyncio
async def test_image_metadata_and_keys_across_process_boundary(enqueue):
    ids = enqueue("quick")
    await worker._process_job_async(ids[0])
    info = await started(ids)
    assert info["pid"] != os.getpid() and not running(info["pid"])
    assert info["key_supplied"]
    assert not info["key_on_command_line"] and not info["key_in_env"]
    job, item = records(ids)
    assert job.status == "completed" and item.status == "ready"
    assert item.page_count == item.image_count == 1
    assert json.loads(item.processing_stats) == {"pages": 1}
    name = ids.report.name + ".txt"
    assert json.loads(item.source_ref)["original_filename"] == name
    assert json.loads(item.metadata_)["original_filename"] == name
    assert (Path(item.base_path) / "original" / name).read_text() == "quick"
    assert Path(item.full_markdown_path).read_text() == "Teaching notes"
    with get_session_direct() as db:
        [image] = db.get(ContentItem, ids[1]).images
        assert (Path(item.base_path) / image.image_path).read_bytes() == b"test-image"
        assert image.page_number == 1 and image.llm_description == "a test image"
    assert not ids[2].exists()


@pytest.mark.parametrize("mode", ["raise", "exit"])
@pytest.mark.asyncio
async def test_child_failure_is_terminal_and_does_not_expose_keys(enqueue, mode, caplog):
    ids = enqueue(mode)
    await worker._process_job_async(ids[0])
    job, item = records(ids)
    assert job.status == item.status == "failed"
    assert job.error_message == item.error_message and job.completed_at
    assert not Path(item.base_path).exists()
    assert SECRET not in job.error_message + caplog.text
    for file in DATA_DIR.rglob("*"):
        if file.is_file():
            assert SECRET.encode() not in file.read_bytes()


@pytest.mark.asyncio
async def test_delete_while_import_runs_cannot_restore_an_item(enqueue):
    from lamb.library.services.content_service import delete_content_item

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


@pytest.mark.asyncio
async def test_stopping_while_the_document_is_copied_leaves_no_copy(enqueue, monkeypatch):
    copying, go_on, stage = threading.Event(), threading.Event(), worker._stage

    def slow(*args):
        folder = stage(*args)
        copying.set()
        go_on.wait(10)
        return folder

    monkeypatch.setattr(worker, "_stage", slow)
    ids = enqueue("slow")
    task = asyncio.create_task(worker._process_job_async(ids[0]))
    await asyncio.to_thread(copying.wait, 10)
    task.cancel()
    await asyncio.sleep(0.05)
    go_on.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not leftovers()


def test_a_late_file_does_not_keep_the_working_copy(tmp_path, monkeypatch):
    stage, remove, calls = tmp_path / "stage", worker.shutil.rmtree, []
    stage.mkdir()

    def helper_still_writing(path, **kwargs):
        remove(path, **kwargs)
        if not calls:
            stage.mkdir()
            (stage / "late").write_text("synthetic")
        calls.append(path)

    monkeypatch.setattr(worker.shutil, "rmtree", helper_still_writing)
    worker._discard(stage)
    assert len(calls) == 2 and not stage.exists()


@pytest.mark.asyncio
async def test_stop_reaps_process_and_next_start_recovers(enqueue):
    ids = enqueue("blocked")
    await worker.start_worker()
    try:
        info = await started(ids)
    finally:
        await worker.stop_worker()
    assert not running(info["pid"]) and not worker.is_worker_running()
    assert not worker._dispatched and not worker._active
    assert not leftovers()
    job, item = records(ids)
    assert job.status == "processing" and not Path(item.base_path).exists()
    worker.recover_stale_jobs()
    assert records(ids)[0].status == "pending"
    ids[2].write_text("quick")
    await worker._process_job_async(ids[0])
    assert records(ids)[0].attempts == 2 and records(ids)[1].status == "ready"


@pytest.mark.asyncio
async def test_status_endpoint_includes_the_timeout(enqueue, client, monkeypatch):

    monkeypatch.setattr(worker, "IMPORT_TASK_TIMEOUT_SECONDS", 1)
    ids = enqueue("blocked")
    job, item = await terminal(ids)
    response = await client.get(
        f"/libraries/{job.library_id}/items/{item.id}/status"
    )
    assert response.status_code == 200
    assert response.json() == {
        "status": "failed",
        "item_id": item.id,
        "error_message": job.error_message,
        "processing_stats": {"timed_out": True, "timeout_seconds": 1},
        "problem": "timeout",
    }


@pytest.mark.asyncio
async def test_queued_work_deleted_before_pickup_never_invokes_plugin(enqueue):
    from lamb.library.services.content_service import delete_content_item

    ids = enqueue("quick")
    _, item = records(ids)
    with get_session_direct() as db:
        assert delete_content_item(db, item.organization_id, item.library_id, item.id)
    await worker._process_job_async(ids[0])
    assert not ids.report.with_suffix(".started").exists()
    assert not Path(item.base_path).exists()


@pytest.mark.asyncio
async def test_repeated_delivery_of_completed_job_never_replaces_content(enqueue):
    ids = enqueue("quick")
    await worker._process_job_async(ids[0])
    job, item = records(ids)
    assert job.status == "completed" and item.status == "ready"
    marker = ids.report.with_suffix(".started")
    marker.unlink()
    await worker._process_job_async(ids[0])
    assert records(ids)[0].attempts == 1 and not marker.exists()
    assert Path(item.full_markdown_path).read_text() == "Teaching notes"


@pytest.mark.slow
@pytest.mark.asyncio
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
        assert not leftovers()
    if before is not None:
        assert len(list(fds.iterdir())) <= before + 2
    assert memory_kib() < initial + 16 * 1024
    healthy = enqueue("quick")
    await worker._process_job_async(healthy[0])
    assert records(healthy)[1].status == "ready"


@pytest.mark.asyncio
async def test_converter_cannot_read_lamb_or_its_environment(enqueue, monkeypatch):
    monkeypatch.setenv("LAMB_JWT_SECRET", "private-signing-value")
    ids = enqueue("quick")
    await worker._process_job_async(ids.job)
    info = await started(ids)
    assert not [name for name in info["environment"] if name.startswith(("LAMB_", "OPENAI", "SIGNUP", "LTI"))]
    if os.geteuid() != 0:
        pytest.skip("Only an installation running as root can give the converter another user")
    assert info["user"] == settings.CONVERTER_ID and info["groups"] == []
    assert info["readable"] == []
    # What it wrote belongs to LAMB once accepted.
    base = Path(records(ids)[1].base_path)
    assert {path.stat().st_uid for path in (base, *base.rglob("*"))} == {0}


@pytest.mark.parametrize("mode", ["link", "original"])
@pytest.mark.asyncio
async def test_only_plain_files_of_its_own_are_accepted(enqueue, mode):
    ids = enqueue(mode)
    await worker._process_job_async(ids.job)
    job, item = records(ids)
    assert job.status == item.status == "failed" and ids.report.with_suffix(".finished").exists()
    assert not Path(item.base_path).exists() and not leftovers()
    assert ids.source.read_text() == mode


@pytest.mark.asyncio
async def test_a_busy_database_does_not_end_the_queue(enqueue, monkeypatch, caplog):
    pending, calls = worker._pending, []

    def busy():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("database is locked")
        return pending()

    monkeypatch.setattr(worker, "_pending", busy)
    ids = enqueue("quick")
    await worker.start_worker()
    try:
        assert (await terminal(ids))[0].status == "completed"
    finally:
        await worker.stop_worker()
    assert "Could not read the import queue" in caplog.text
