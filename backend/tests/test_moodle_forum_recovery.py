"""An uncertain post is durable. Inspection reports a count without returning the fingerprint."""
from types import SimpleNamespace
import json
import os
import shutil
import time

import pytest

from lamb.moodle import forum_delivery as delivery
from lamb.private_storage import file_lock
from lamb.storage_lifecycle import OwnerStorage, owners, sweep_batch


SCHOOL = {"base_url": "https://course.example.test", "moodle_user_id": 321}
REPLY = {"post_id": 71, "subject": "Exercise review", "message": "A private draft."}


def attempt(root, params=REPLY):
    rt = SimpleNamespace(cache_root=root / "moodle", context={"course_id": 11},
                         store=SimpleNamespace(organization_id=17, owner_id=4))
    return delivery.deliver(rt, None, SCHOOL, "forum.reply", params, lambda: None)


@pytest.fixture
def delayed(tmp_path, monkeypatch):
    outbound = []

    def lost(client, key, params):
        outbound.append(params)
        raise TimeoutError

    monkeypatch.setattr(delivery, "write_forum", lost)
    with pytest.raises(ValueError, match="Check the course forum"):
        attempt(tmp_path)
    assert outbound == [REPLY]
    record = tmp_path / "moodle/forum-outcomes/17/4/pending.json"
    assert record.is_file()
    return tmp_path, record, outbound


def inventory(root, owner=4):
    return OwnerStorage(17, owner, root=root).inspect()["stores"]["forum_outcomes"]


def test_private_inventory_counts_outcomes_not_files(delayed):
    root, record, sent = delayed
    with pytest.raises(ValueError):
        attempt(root, {**REPLY, "post_id": 99})
    assert len(sent) == 2
    state = inventory(root)
    assert state["records"] == 2 and state["bytes"] == record.stat().st_size
    assert state["record_limit"] == 10000 and state["bytes"] < state["quota_bytes"]
    assert state["bytes"] > 0 and "durable" in state["policy"]
    assert not any(key in json.dumps(state) for key in json.loads(record.read_text()))
    assert not any(word in json.dumps(state) for word in ("draft", "Exercise", "example.test"))
    assert inventory(root, 5)["records"] == 0


def test_forum_only_owner_is_swept_and_only_old_staging_files_expire(delayed):
    root, record, sent = delayed
    saved = record.read_bytes()
    old = record.parent / ".pending-old"
    recent = record.parent / ".pending-recent"
    for p in (old, recent):
        p.write_text("staging")
    os.utime(old, (10, 10))
    os.utime(record, (10, 10))
    assert list(owners(root)) == [(17, 4)]
    assert sweep_batch(owners(root), root, limit=32)
    assert not old.exists() and recent.exists()
    assert record.read_bytes() == saved
    with pytest.raises(ValueError, match="Check the course forum"):
        attempt(root)
    assert sent == [REPLY]


def test_busy_writer_is_skipped_during_inspection_and_cleanup(delayed):
    root, record, _ = delayed
    stage = record.parent / ".pending-busy"
    stage.write_text("staging")
    os.utime(stage, (10, 10))
    with file_lock(record.parent):
        with pytest.raises(ValueError, match="busy"):
            inventory(root)
        with pytest.raises(ValueError, match="busy"):
            OwnerStorage(17, 4, root=root).clean()
        assert stage.exists()
    OwnerStorage(17, 4, root=root).clean()
    assert not stage.exists() and inventory(root)["records"] == 1


def test_restored_school_keeps_pending_outcome_after_inactive_cleanup(delayed):
    root, record, sent = delayed
    other = root / "restored"
    shutil.copytree(root / "moodle", other / "moodle")
    OwnerStorage(17, 4, root=other).clean(now=time.time() + 366 * 86400)
    assert inventory(other)["records"] == 1
    with pytest.raises(ValueError, match="Check the course forum"):
        attempt(other)
    assert sent == [REPLY]
    assert record.read_bytes() == (other / record.relative_to(root)).read_bytes()


def test_explicit_success_releases_the_slot(tmp_path, monkeypatch):
    monkeypatch.setattr(delivery, "write_forum", lambda *_: {"post_id": 11})
    assert attempt(tmp_path) == {"post_id": 11}
    assert inventory(tmp_path)["records"] == 0


def test_corrupt_delivery_inventory_stays_on_disk(delayed):
    root, record, sent = delayed
    record.write_text('{"bad": "unreadable"}')
    with pytest.raises(ValueError):
        inventory(root)
    OwnerStorage(17, 4, root=root).clean()
    assert record.read_text() == '{"bad": "unreadable"}'
    with pytest.raises(ValueError):
        attempt(root)
    assert sent == [REPLY]
