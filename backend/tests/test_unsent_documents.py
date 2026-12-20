"""Lost receipts must not duplicate a conversation or restore a discarded unsent file."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest

from lamb import conversations
from tests.test_student_uploads import PAGE, asked, attach, enter, new_chat, place, send


def start(place, api, nonce, which='sees'):
    return place["client"].post(f"{api}/chats", headers=PAGE, json={
        "assistant_id": place[which], "request_id": str(nonce),
    })


def upload(place, api, chat, receipt, revision=0, data=b'file text', name='lesson.txt'):
    return attach(place, api, chat, name, data, {**PAGE, "X-Lamb-Upload": f"{receipt}:{revision}"})


def cancel(place, api, chat, receipt, revision=0):
    return place["client"].delete(f"{api}/chats/{chat}/uploads/{receipt}?revision={revision}", headers=PAGE)


def read(place, api, chat):
    return place["client"].get(f"{api}/chats/{chat}").json()


def test_retry_of_student_chat_creation_is_scoped_to_the_enrollment(place):
    api = enter(place, "chat-receipt")
    first = uuid4()
    chat = start(place, api, first).json()['id']
    assert start(place, api, first).json() == {"id": chat}
    assert start(place, api, first, "blind").status_code == 409
    assert len(place["client"].get(f"{api}/history").json()["chats"]) == 1
    assert start(place, api, uuid4()).json()['id'] != chat
    enter(place, "chat-other")
    assert start(place, api, first).json()['id'] != chat
    assert place["client"].get(f"{api}/chats/{chat}").status_code == 404


def test_new_chat_retry_preserves_existing_work(place, asked):
    api = enter(place, "chat-reopen")
    first = uuid4()
    chat = start(place, api, first).json()['id']
    assert send(place, api, chat, "A question")[0].status_code == 200
    assert start(place, api, first).json()['id'] == chat
    assert [m["role"] for m in read(place, api, chat)["messages"]] == ["user", "assistant"]
    assert len(asked) == 1


def test_only_the_uncertain_copy_is_discarded_even_with_the_same_name_and_contents(place):
    api = enter(place, "discard-same-name")
    cid = new_chat(place, api)
    a, b = uuid4(), uuid4()
    keep = upload(place, api, cid, a).json()["id"]
    lost = upload(place, api, cid, b).json()["id"]
    assert keep != lost
    for _ in range(2):
        assert cancel(place, api, cid, b).status_code == 204
        saved = read(place, api, cid)
        assert [f["id"] for f in saved["attachments"]] == [keep]
        assert saved["revision"] == 1
    assert place["client"].get(f"{api}/chats/{cid}/files/{keep}").content == b"file text"
    assert upload(place, api, cid, b).status_code == 409
    assert len(read(place, api, cid)["attachments"]) == 1
    assert upload(place, api, cid, uuid4(), revision=1).status_code == 201


def test_duplicate_upload_receipts_cannot_replace_the_file(place):
    api = enter(place, "discard-different-file")
    cid = new_chat(place, api)
    key = uuid4()
    first = upload(place, api, cid, key).json()
    assert upload(place, api, cid, key).json() == first
    assert upload(place, api, cid, key, data=b"Different").status_code == 409
    assert upload(place, api, cid, key, name="different.txt").status_code == 409
    assert [f["id"] for f in read(place, api, cid)["attachments"]] == [first["id"]]


def test_another_tab_cannot_discard_a_sent_file(place, asked):
    api = enter(place, "discard-sent")
    cid = new_chat(place, api)
    key = uuid4()
    fid = upload(place, api, cid, key).json()["id"]
    response, question = send(place, api, cid, "Question", [fid])
    assert response.status_code == 200
    assert cancel(place, api, cid, key).status_code == 409
    assert read(place, api, cid)["attachments"][0]["message_id"] == question
    assert len(asked) == 1


def test_a_discard_arriving_before_the_upload_is_final(place):
    api = enter(place, "discard-ahead")
    cid = new_chat(place, api)
    key = uuid4()
    assert cancel(place, api, cid, key).status_code == 204
    assert upload(place, api, cid, key).status_code == 409
    assert not read(place, api, cid)["attachments"]


def test_a_discard_during_file_read_prevents_a_late_write(place, monkeypatch):
    api = enter(place, "discard-during-read")
    cid = new_chat(place, api)
    key = uuid4()
    started, resume = Event(), Event()

    def hold(*args):
        started.set()
        assert resume.wait(10)
        return 'worksheet'

    monkeypatch.setattr(conversations, "document_preview", hold)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(upload, place, api, cid, key)
        try:
            assert started.wait(10)
            assert cancel(place, api, cid, key).status_code == 204
        finally:
            resume.set()
        assert future.result().status_code == 409
    assert not read(place, api, cid)["attachments"]


def test_upload_receipts_belong_to_one_conversation(place):
    api = enter(place, "discard-another-chat")
    a, b = new_chat(place, api), new_chat(place, api)
    key = uuid4()
    assert upload(place, api, a, key).status_code == upload(place, api, b, key).status_code == 201
    assert cancel(place, api, b, key).status_code == 204
    assert len(read(place, api, a)["attachments"]) == 1
    assert not read(place, api, b)["attachments"]
    other = enter(place, "different-student")
    assert cancel(place, other, a, key).status_code == 404
    enter(place, "discard-another-chat")
    assert len(read(place, api, a)["attachments"]) == 1


@pytest.mark.parametrize("value", ["missing", "bad:0", f"{uuid4()}:-1", f"{uuid4()}:1.5", f"{uuid4()}:"])
def test_malformed_upload_receipt_never_drops_to_an_untracked_upload(place, value):
    api = enter(place, "discard-malformed")
    cid = new_chat(place, api)
    response = attach(place, api, cid, 'lesson.txt', b'first', {**PAGE, 'X-Lamb-Upload': value})
    assert response.status_code == 422
    assert not read(place, api, cid)["attachments"]
