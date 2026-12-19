"""A busy document reader is retryable. Transient failures never replace a handout."""
import hashlib
import json
from unittest.mock import Mock

import pytest

from lamb import attachment_text as reader
from lamb import conversations
from tests import test_creator_attachments as teacher
from tests import test_student_uploads as student
from tests.test_creator_attachments import calls, pdf, school
from tests.test_student_uploads import asked, place


@pytest.fixture
def capacity(monkeypatch):
    gate = Mock()
    gate.acquire.return_value = False
    monkeypatch.setattr(reader, "_WORKERS", gate)
    return gate


def test_busy_reader_retries_the_same_bytes_after_capacity_returns(capacity):
    raw = pdf()
    digest = hashlib.sha256(raw).hexdigest()
    conversations._TEXT_CACHE.pop(digest, None)
    with pytest.raises(reader.ReaderUnavailable):
        conversations.document_text(conversations.PDF, raw, digest)
    assert digest not in conversations._TEXT_CACHE
    capacity.release.assert_not_called()
    capacity.acquire.return_value = True
    assert conversations.document_text(conversations.PDF, raw, digest) == "Study trees."
    assert conversations.document_text(conversations.PDF, raw, digest) == "Study trees."
    assert capacity.acquire.call_count == 2 and capacity.release.call_count == 1


def test_failed_read_is_not_a_cached_empty_page(monkeypatch):
    raw = b"Reader may be restarted"
    digest = hashlib.sha256(raw).hexdigest()
    conversations._TEXT_CACHE.pop(digest, None)
    get = Mock(side_effect=["", "Working"])
    monkeypatch.setattr(conversations, "document_preview", get)
    assert not conversations.document_text(conversations.PDF, raw, digest)
    assert digest not in conversations._TEXT_CACHE
    assert conversations.document_text(conversations.PDF, raw, digest) == "Working"


def test_student_can_upload_after_reader_recovers(place, capacity):
    api = student.enter(place, "document-reader")
    cid = student.new_chat(place, api)
    raw = pdf()
    result = student.attach(place, api, cid, "trees.pdf", raw)
    assert result.status_code == 503 and result.json()["detail"]["code"] == "readerBusy"
    assert not place["client"].get(f"{api}/chats/{cid}").json()["attachments"]
    capacity.acquire.return_value = True
    assert student.attach(place, api, cid, "trees.pdf", raw).status_code == 201


def test_creator_can_upload_after_reader_recovers(school, calls, capacity):
    raw = pdf()
    result = teacher.send(school, ("trees.pdf", raw))
    assert result.status_code == 503 and result.json()["detail"]["code"] == "readerBusy"
    calls.assert_not_called()
    capacity.acquire.return_value = True
    assert teacher.send(school, ("trees.pdf", raw)).status_code == 200
    assert "Study trees." in json.dumps(calls.call_args.kwargs["request"]["messages"])


def test_failed_read_before_model_restores_question_and_file(place, asked, capacity):
    api = student.enter(place, "turn-recovery")
    cid = student.new_chat(place, api)
    raw = pdf()
    capacity.acquire.return_value = True
    file = student.attach(place, api, cid, "trees.pdf", raw).json()["id"]
    conversations._TEXT_CACHE.pop(hashlib.sha256(raw).hexdigest(), None)
    capacity.acquire.return_value = False
    result, _ = student.send(place, api, cid, "Read", [file])
    assert result.status_code == 503 and result.json()["detail"]["code"] == "readerBusy"
    assert not asked
    saved = place["client"].get(f"{api}/chats/{cid}").json()
    assert not saved["messages"] and not saved["answer_pending"]
    assert saved["attachments"][0]["message_id"] == ""
    capacity.acquire.return_value = True
    assert student.send(place, api, cid, "Read", [file])[0].status_code == 200
    assert len(asked) == 1 and json.dumps(asked[0]).count("Study trees.") == 1


def test_reading_the_file_is_outside_the_writer_transaction(place, asked, monkeypatch):
    api = student.enter(place, "file-read-lock")
    cid = student.new_chat(place, api)
    file = student.attach(place, api, cid, "trees.txt", b"Study trees.").json()["id"]
    original = conversations._files_by_message
    observed = []

    def read(conn, *args):
        observed.append(conn.in_transaction)
        return original(conn, *args)

    monkeypatch.setattr(conversations, "_files_by_message", read)
    response, _ = student.send(place, api, cid, "Read", [file])
    assert response.status_code == 200 and len(asked) == 1
    assert observed == [False]
