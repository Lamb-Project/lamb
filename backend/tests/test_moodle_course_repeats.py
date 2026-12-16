"""Course batches with a new approval for previously imported documents."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import respx

from lamb.aac.liteshell.http_client import APIResponseError
from lamb.aac.liteshell.shell import LiteShell, prepare_command
from lamb.moodle.imports import store_for_runtime
from tests.test_moodle_folders import folder, listed
from tests.test_moodle_store import stores


class Destination:
    def __init__(self):
        self.jobs = {}
        self.posts = []
        self.failure = None

    async def post(self, url, **kwargs):
        self.posts.append(url)
        identifier = len(self.posts)
        params = kwargs["data"]
        self.jobs[identifier] = {
            "id": identifier, "collection_id": 12, "status": "completed",
            "plugin_params": {"moodle_provenance": json.loads(params["moodle_provenance"])},
        }
        return {"status": "success", "file_registry_id": identifier}

    async def get(self, url, **kwargs):
        if self.failure:
            raise self.failure
        job_id = int(url.split("/")[-1])
        if job_id not in self.jobs:
            raise APIResponseError(404, "Gone")
        return self.jobs[job_id]


def exercise(folder):
    runtime, state, _ = folder
    listed(runtime)
    dest = Destination()
    shell = LiteShell("", "", "fixture", 1, user_id=7, moodle=runtime)
    shell._http_client = SimpleNamespace(get=dest.get, post=dest.post, delete=AsyncMock())

    def batch(suffix="", *, expect_error=None):
        command = "moodle import course 10 --module 22 --to kb 12 " + suffix
        key, _, params, _ = prepare_command(command)
        review = runtime.prepare_import(key.removeprefix("moodle."), params)
        result = asyncio.run(shell.execute(command, confirmed=True, review=review))
        if expect_error:
            assert not result.success and expect_error in result.error
            return
        assert result.success, result.error
        return result.data

    return runtime, state, dest, batch


@respx.mock
def test_new_review_without_changes_reuses_only_verified_documents(folder):
    runtime, _, dest, batch = exercise(folder)
    first = batch()
    assert first["counts"] == {"completed": 3}
    second = batch()
    assert len(dest.posts) == 3
    assert first["batch_id"] != second["batch_id"]
    assert second["status"] == "completed" and second["duplicate_count"] == 3
    assert [r["import_id"] for r in first["files"]] == [r["import_id"] for r in second["files"]]
    assert all(r["duplicate"] and r["result"]["duplicate"] for r in second["files"])
    assert "NESTED_EVIDENCE" not in json.dumps(second)
    store = store_for_runtime(runtime)
    assert len(list(store.receipt_ids())) == 3
    status = runtime.execute("folder.status", {"batch_id": second["batch_id"]})
    assert status == second


@respx.mock
def test_changes_only_reimport_the_affected_document_and_chunk_settings_matter(folder):
    _, state, dest, batch = exercise(folder)
    batch()
    state["files"]["/same.md"] = b"New teaching material"
    changed = batch()
    assert len(dest.posts) == 4 and changed["duplicate_count"] == 2
    assert [f["path"] for f in changed["files"] if not f.get("duplicate")] == ["/same.md"]
    new_chunks = batch("--chunk-size 500")
    assert len(dest.posts) == 7 and new_chunks.get("duplicate_count", 0) == 0
    assert batch("--chunk-size 500")["duplicate_count"] == 3
    assert len(dest.posts) == 7


@pytest.mark.parametrize("how", ["deleted", "missing"])
@respx.mock
def test_removed_job_can_be_reimported(folder, how):
    _, _, dest, batch = exercise(folder)
    batch()
    if how == "deleted":
        dest.jobs[1]["status"] = "deleted"
    else:
        del dest.jobs[1]
    result = batch()
    assert result["status"] == "completed" and len(dest.posts) == 4
    assert result["duplicate_count"] == 2


@pytest.mark.parametrize("how", ["account", "site", "module", "course", "destination", "path", "converted"])
@respx.mock
def test_unrelated_receipts_are_never_reused(folder, how):
    runtime, _, dest, batch = exercise(folder)
    previous = batch()["files"][0]["import_id"]
    store = store_for_runtime(runtime)
    item = store.get("receipts", previous)
    where, key = {"account": ("binding", "moodle_user_id"), "site": ("binding", "base_url"),
                  "module": ("source", "module_id"), "course": ("source", "course_id"),
                  "destination": ("destination", "kb_id"), "path": ("source", "source_path"),
                  "converted": ("review", "converted_hash")}[how]
    item[where][key] = "different"
    store.put("receipts", previous, item)
    result = batch()
    assert result["status"] == "completed" and len(dest.posts) == 4
    assert result["duplicate_count"] == 2


@pytest.mark.parametrize("how", ["transfer", "job", "collection", "pending", "uncertain", "null", "malformed"])
@respx.mock
def test_cannot_rely_on_unverified_or_incomplete_upload(folder, how):
    runtime, _, dest, batch = exercise(folder)
    previous = batch()["files"][0]["import_id"]
    job = dest.jobs[1]
    if how == "uncertain":
        store = store_for_runtime(runtime)
        receipt = store.get("receipts", previous)
        receipt["status"] = "outcome_unknown"
        store.put("receipts", previous, receipt)
    elif how == "null":
        dest.jobs[1] = None
    elif how == "malformed":
        dest.jobs[1] = []
    elif how == "transfer":
        job["plugin_params"]["moodle_provenance"]["transfer_id"] = "mismatch"
    elif how == "job":
        job["id"] = 2
    elif how == "collection":
        job["collection_id"] = 40
    else:
        job["status"] = "processing"
    result = batch()
    assert len(dest.posts) == 3 and result["outcome"] == "reconciliation_needed"
    assert result["duplicate_count"] == 2
    assert result["files"][0]["status"] == "prior_unverified"
    assert "inspect" in result["files"][0]["action"].lower()


@respx.mock
def test_temporarily_unreachable_kb_never_triggers_a_second_upload(folder):
    _, _, dest, batch = exercise(folder)
    batch()
    dest.failure = APIResponseError(503, "Offline")
    assert batch()["outcome"] == "retryable"
    assert len(dest.posts) == 3


@pytest.mark.parametrize("how", ["import_id", "file_registry_id", "other"])
@respx.mock
def test_bad_proof_does_not_mark_a_document_completed(folder, how):
    runtime, _, dest, batch = exercise(folder)
    first, second = batch(), batch()
    storage = store_for_runtime(runtime)
    ticket = storage.get("reviews", second["batch_id"])
    key = ticket["children"][0]
    child = storage.get("reviews", key)
    if how == "other":
        child["reused"]["import_id"] = first["files"][1]["import_id"]
    else:
        child["reused"][how] = 0
    storage.put("reviews", key, child)
    status = runtime.execute("folder.status", {"batch_id": second["batch_id"]})
    assert status["files"][0]["status"] == "unreadable"
    assert status["duplicate_count"] == 2 and len(dest.posts) == 3


@pytest.mark.parametrize("matched", [True, False])
@respx.mock
def test_existing_receipts_require_matching_timestamp_before_transfer_ids(folder, matched):
    runtime, _, dest, batch = exercise(folder)
    key = batch()["files"][0]["import_id"]
    store = store_for_runtime(runtime)
    item = store.get("receipts", key)
    item.pop("transfer_id")
    store.put("receipts", key, item)
    metadata = dest.jobs[1]["plugin_params"]["moodle_provenance"]
    metadata.pop("transfer_id")
    metadata.pop("converted_hash")
    if not matched:
        metadata["imported_at"] = "unknown"
    result = batch()
    assert result["duplicate_count"] == (3 if matched else 2)
    assert result["outcome"] == ("completed" if matched else "reconciliation_needed")
    assert len(dest.posts) == 3


@respx.mock
def test_rotation_during_job_lookup_invalidates_the_decision(folder, monkeypatch):
    runtime, _, dest, batch = exercise(folder)
    batch()
    original_result_binding = runtime.result_binding
    jobs = dest.jobs

    class Rotate(dict):
        def __getitem__(self, key):
            monkeypatch.setattr(runtime, "result_binding", lambda: dict(original_result_binding(), generation="rotated"))
            return jobs[key]

    dest.jobs = Rotate(jobs)
    batch(expect_error="Moodle connection changed")
    assert len(dest.posts) == 3


@respx.mock
def test_an_old_unrelated_single_file_receipt_can_be_incomplete(folder):
    runtime, _, dest, batch = exercise(folder)
    store = store_for_runtime(runtime)
    old = "01234567-89ab-cdef-0123-456789abcdef"
    store.put("receipts", old, {"import_id": old, "destination": {"single_file": True}})
    assert batch()["status"] == "completed"
    assert batch()["duplicate_count"] == 3 and len(dest.posts) == 3
