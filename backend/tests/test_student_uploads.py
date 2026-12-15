"""Files and pictures in the student chat (access design of 13 December 2026, decisions 19, 26, 33).

Uploads are switched on per organization, up to the organization's limit (2 MB unless an
administrator changed it). A file waits with the conversation until the student sends a
message; it then belongs to that message and travels with the conversation to the assistant:
a document as a message of its own just before the question, so that the prompt template and
the knowledge-base search use the question alone; a picture with the question, and only to an
assistant set to read pictures.
"""
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from lamb import auth, conversations
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant
from lamb.lti_activity_manager import LtiActivityManager
from lamb.modules.chat import student

API = "/lamb/v1/modules/chat/student"
PAGE = {"x-lamb-chat": "1"}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
LIMIT = 64 * 1024


def tutor(db, org, owner, name, vision):
    return db.add_assistant(Assistant(
        name=f"{name} {uuid.uuid4().hex[:6]}", organization_id=org, owner=owner,
        api_callback=json.dumps({"prompt_processor": "simple_augment", "rag_processor": "no_rag", "connector": "bypass",
                                 "llm": "simple-bypass", "capabilities": {"vision": vision}}),
        description="", system_prompt="Teach.", prompt_template="{user_input}", pre_retrieval_endpoint="",
        post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=0, RAG_collections=""))


@pytest.fixture(scope="module")
def place():
    import main
    db = LambDatabaseManager()
    tag = uuid.uuid4().hex[:8]
    org = db.create_organization(f"uploads-{tag}", "Uploads", config={"features": {"student_uploads": True},
                                                                      "upload_limit_bytes": LIMIT})
    email = f"teacher-{tag}@example.invalid"
    db.create_creator_user(user_email=email, user_name="teacher", password="a-password-0123456789", organization_id=org)
    sees, blind = tutor(db, org, email, "Sees", True), tutor(db, org, email, "Blind", False)
    activity = LtiActivityManager().configure_activity(f"uploads-{tag}", org, [sees, blind], email,
                                                       activity_name="Uploads", chat_visibility_enabled=False)
    return {"db": db, "org": org, "activity": activity, "sees": sees, "blind": blind,
            "client": TestClient(main.app, raise_server_exceptions=False)}


@pytest.fixture
def asked(monkeypatch):
    """What the assistant received, turn by turn."""
    import lamb.completions.main as runner
    real, seen = runner.run_lamb_assistant, []

    async def spy(request, assistant, *args, **kwargs):
        seen.append(json.loads(json.dumps(request["messages"])))
        return await real(request, assistant, *args, **kwargs)
    monkeypatch.setattr(runner, "run_lamb_assistant", spy)
    return seen


def enter(place, subject):
    uid = student.enrollment(place["activity"], subject, subject, subject.title(), False)
    place["client"].cookies.set(student.COOKIE, auth.create_token({
        "scope": "activity_chat", "type": "native_student_chat", "activity": place["activity"]["id"],
        "participant": uid, "lms_instance": ""}))
    return f"{API}/{place['activity']['id']}"


def new_chat(place, api, which="sees"):
    return place["client"].post(f"{api}/chats", headers=PAGE, json={"assistant_id": place[which]}).json()["id"]


def attach(place, api, chat, name, data, headers=PAGE):
    return place["client"].post(f"{api}/chats/{chat}/files", headers=headers, files={"file": (name, data)})


def send(place, api, chat, text, files=()):
    revision = place["client"].get(f"{api}/chats/{chat}").json()["revision"]
    request_id = str(uuid.uuid4())
    answer = place["client"].post(f"{api}/chats/{chat}/turn", headers=PAGE, json={
        "content": text, "revision": revision, "request_id": request_id, "attachments": list(files)})
    return answer, request_id


def test_the_page_learns_whether_it_may_upload_and_which_assistants_read_pictures(place):
    api = enter(place, "lms-u1")
    uploads = place["client"].get(f"{api}/history").json()["uploads"]
    assert uploads == {"enabled": True, "limit_bytes": LIMIT, "pictures": [place["sees"]],
                       "assistant_limits": {str(place["sees"]): LIMIT, str(place["blind"]): LIMIT},
                       "conversation_limit_bytes": conversations.MAX_BYTES_PER_CONVERSATION,
                       "text_limit": conversations.MAX_ATTACHED_TEXT}


def test_a_document_waits_for_the_message_and_reaches_the_assistant_before_the_question(place, asked):
    api = enter(place, "lms-u2")
    chat = new_chat(place, api)
    added = attach(place, api, chat, "notes.txt", "Photosynthesis needs light.".encode())
    assert added.status_code == 201, added.text
    file_id = added.json()["id"]
    waiting = place["client"].get(f"{api}/chats/{chat}").json()["attachments"]
    assert [(f["id"], f["message_id"]) for f in waiting] == [(file_id, "")]
    answer, question = send(place, api, chat, "What do my notes say?", [file_id])
    assert answer.status_code == 200 and '"done":true' in answer.text
    told = asked[-1]
    assert told[-2] == {"role": "user", "content": "[Attached file: notes.txt]\nPhotosynthesis needs light."}
    assert told[-1] == {"role": "user", "content": "What do my notes say?"}
    sent = place["client"].get(f"{api}/chats/{chat}").json()["attachments"]
    assert [(f["id"], f["message_id"]) for f in sent] == [(file_id, question)]
    # The document stays with its message in later turns, and cannot be taken back.
    answer, _ = send(place, api, chat, "And then?")
    assert answer.status_code == 200
    later = asked[-1]
    assert later[0]["content"].startswith("[Attached file: notes.txt]") and later[1]["content"] == "What do my notes say?"
    assert place["client"].delete(f"{api}/chats/{chat}/files/{file_id}", headers=PAGE).status_code == 404


def test_a_picture_goes_only_to_an_assistant_that_reads_pictures(place, asked):
    api = enter(place, "lms-u3")
    chat = new_chat(place, api, "sees")
    picture = attach(place, api, chat, "leaf.png", PNG)
    assert picture.status_code == 201, picture.text
    answer, _ = send(place, api, chat, "What is this?", [picture.json()["id"]])
    assert answer.status_code == 200
    content = asked[-1][-1]["content"]
    assert content[0] == {"type": "text", "text": "What is this?"}
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    other = new_chat(place, api, "blind")
    refused = attach(place, api, other, "leaf.png", PNG)
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "noPictures"


@pytest.mark.parametrize("name, data, status, code", [
    ("program.exe", b"MZ\x90\x00" + b"\x00" * 32, 415, "fileType"),
    ("page.png", b"<html><script>alert(1)</script></html>", 415, "fileType"),     # a name is not a picture
    ("latin.txt", "caf\xe9".encode("latin-1"), 415, "fileType"),                 # text must be UTF-8
    ("empty.txt", b"", 415, "fileType"),
    ("scan.pdf", b"%PDF-1.4\n%%EOF\n", 422, "noText"),                           # no text to read
    ("big.txt", b"a" * (LIMIT + 1), 413, "tooLarge"),
    ("huge.txt", b"a" * (LIMIT + 32 * 1024), 413, "tooLarge"),                   # refused by its stated length
])
def test_what_is_refused(place, name, data, status, code):
    api = enter(place, "lms-u4")
    chat = new_chat(place, api)
    refused = attach(place, api, chat, name, data)
    assert refused.status_code == status, refused.text
    assert refused.json()["detail"]["code"] == code
    assert place["client"].get(f"{api}/chats/{chat}").json()["attachments"] == []


def test_a_file_not_yet_sent_can_be_taken_back_and_five_wait_at_most(place):
    api = enter(place, "lms-u5")
    chat = new_chat(place, api)
    ids = [attach(place, api, chat, f"part-{n}.md", f"# Part {n}".encode()).json()["id"] for n in range(5)]
    sixth = attach(place, api, chat, "part-6.md", b"# Part 6")
    assert sixth.status_code == 409 and sixth.json()["detail"]["code"] == "tooManyFiles"
    assert place["client"].delete(f"{api}/chats/{chat}/files/{ids[0]}", headers=PAGE).status_code == 204
    assert attach(place, api, chat, "part-6.md", b"# Part 6").status_code == 201
    assert send(place, api, chat, "Six parts", ids[1:] + [str(uuid.uuid4())])[0].status_code == 409


def test_only_the_page_its_participant_and_an_open_conversation_can_upload(place):
    api = enter(place, "lms-u6")
    chat = new_chat(place, api)
    assert attach(place, api, chat, "a.txt", b"text", headers={}).status_code == 403
    enter(place, "lms-u7")
    assert attach(place, api, chat, "a.txt", b"text").status_code == 404           # someone else's conversation
    api = enter(place, "lms-u6")
    assert place["client"].patch(f"{api}/chats/{chat}", headers=PAGE, json={"archived": True}).status_code == 200
    assert attach(place, api, chat, "a.txt", b"text").status_code == 409


def test_uploads_stay_off_where_the_organization_has_not_switched_them_on(place):
    db = place["db"]
    config = db.get_organization_by_id(place["org"])["config"]
    config["features"]["student_uploads"] = False
    db.update_organization_config(place["org"], config)
    try:
        api = enter(place, "lms-u8")
        chat = new_chat(place, api)
        refused = attach(place, api, chat, "a.txt", b"text")
        assert refused.status_code == 403 and refused.json()["detail"]["code"] == "uploadsOff"
        assert place["client"].get(f"{api}/history").json()["uploads"]["enabled"] is False
    finally:
        config["features"]["student_uploads"] = True
        db.update_organization_config(place["org"], config)


def test_the_file_type_is_read_from_its_bytes():
    assert conversations.sniff(PNG, "anything.bin") == ("image", "image/png")
    assert conversations.sniff(b"\xff\xd8\xff\xe0rest", "x") == ("image", "image/jpeg")
    assert conversations.sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 ", "x") == ("image", "image/webp")
    assert conversations.sniff(b"<svg xmlns='http://www.w3.org/2000/svg'/>", "x.svg") is None
    assert conversations.sniff(b"PK\x03\x04", "notes.docx")[1].endswith("wordprocessingml.document")
    assert conversations.sniff(b"PK\x03\x04", "archive.zip") is None


def test_a_conversation_holds_a_bounded_amount_of_files(place, monkeypatch):
    monkeypatch.setattr(conversations, "MAX_FILES_PER_CONVERSATION", 2)
    api = enter(place, "lms-u9")
    chat = new_chat(place, api)
    first = [attach(place, api, chat, f"n{n}.txt", f"note {n}".encode()).json()["id"] for n in range(2)]
    full = attach(place, api, chat, "n3.txt", b"note 3")
    assert full.status_code == 409 and full.json()["detail"]["code"] == "conversationFull"
    assert send(place, api, chat, "Two notes", first)[0].status_code == 200
    assert attach(place, api, chat, "n3.txt", b"note 3").json()["detail"]["code"] == "conversationFull"


def test_withdrawing_only_the_last_reference_releases_the_blob_and_text_cache(place):
    from contextlib import closing
    from hashlib import sha256
    api = enter(place, "withdraw")
    data = b"Withdrawing this draft across two conversations"
    digest = sha256(data).hexdigest()
    files = []
    for _ in range(2):
        cid = new_chat(place, api)
        fid = attach(place, api, cid, "identical.txt", data).json()["id"]
        files.append((cid, fid))
    assert conversations.document_text("text/plain", data, digest) == data.decode()
    db = place["db"]
    for remaining, (cid, fid) in zip([True, False], files):
        assert place["client"].delete(f"{api}/chats/{cid}/files/{fid}", headers=PAGE).status_code == 204
        with closing(db.get_connection()) as conn:
            found = conn.execute(f"SELECT 1 FROM {db.table_prefix}attachment_blobs WHERE digest=?", (digest,)).fetchone()
        assert bool(found) == remaining
        assert (digest in conversations._TEXT_CACHE) == remaining


def test_new_policy_is_applied_to_the_pending_file_before_storing_a_question(place):
    api = enter(place, "new-policy")
    cid = new_chat(place, api)
    fid = attach(place, api, cid, "pending.txt", b"Waiting to send").json()["id"]
    db, org = place["db"], place["org"]
    original = db.get_organization_by_id(org)["config"]
    try:
        db.update_organization_config(org, {**original, "upload_limit_bytes": 4})
        refused = send(place, api, cid, "Read", [fid])[0]
        assert refused.status_code == 413 and refused.json()["detail"]["code"] == "tooLarge"
        db.update_organization_config(org, {**original, "features": {"student_uploads": False}})
        refused = send(place, api, cid, "Read", [fid])[0]
        assert refused.status_code == 403 and refused.json()["detail"]["code"] == "uploadsOff"
        assert place["client"].get(f"{api}/chats/{cid}").json()["messages"] == []
        assert place["client"].delete(f"{api}/chats/{cid}/files/{fid}", headers=PAGE).status_code == 204
        assert send(place, api, cid, "A question without a file")[0].status_code == 200
    finally:
        db.update_organization_config(org, original)


def test_tell_the_student_which_limits_apply_and_when_the_assistant_will_receive_an_excerpt(place, asked, monkeypatch):
    monkeypatch.setattr(conversations, "MAX_BYTES_PER_CONVERSATION", 2048)
    monkeypatch.setattr(conversations, "MAX_ATTACHED_TEXT", 8)
    api = enter(place, "file-preview")
    cid = new_chat(place, api)
    policy = place["client"].get(f"{api}/history").json()["uploads"]
    assert policy["limit_bytes"] == 2048 and policy["text_limit"] == 8
    whole = attach(place, api, cid, "whole.txt", b"12345678").json()
    partial = attach(place, api, cid, "partial.txt", b"abcdefghij").json()
    assert whole["truncated"] is False and partial["truncated"] is True
    assert send(place, api, cid, "What arrived?", [whole["id"], partial["id"]])[0].status_code == 200
    documents = asked[-1][-2]["content"]
    assert "12345678" in documents and "abcdefgh" in documents and "abcdefghij" not in documents


def test_json_and_assistant_limit_are_checked_again_for_pending_files(place):
    from contextlib import closing
    api = enter(place, "assistant-cap")
    cid = new_chat(place, api)
    assert attach(place, api, cid, "example.json", b"invalid").status_code == 415
    response = attach(place, api, cid, "example.json", b'{"tree":"oak"}')
    assert response.status_code == 201
    fid = response.json()["id"]
    db, aid = place["db"], place["sees"]
    with closing(db.get_connection()) as c, c:
        sql = f"UPDATE {db.table_prefix}assistants SET api_callback=? WHERE id=?"
        raw = c.execute(f"SELECT api_callback FROM {db.table_prefix}assistants WHERE id=?", (aid,)).fetchone()[0]
        c.execute(sql, (json.dumps({**json.loads(raw), "attachment_limit_bytes": 4}), aid))
    try:
        limits = place["client"].get(f"{api}/history").json()["uploads"]["assistant_limits"]
        assert limits[str(aid)] == 4 and limits[str(place["blind"])] == LIMIT
        assert attach(place, api, cid, "novel.txt", b"abcde").status_code == 413
        assert send(place, api, cid, "Read", [fid])[0].status_code == 413
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(sql, (raw, aid))
