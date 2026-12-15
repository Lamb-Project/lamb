"""Temporary uploads in Creator, never mixed with the student's retained activity files."""
import io
import json
import uuid
from contextlib import closing
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from creator_interface import learning_assistant_proxy as proxy
from lamb import auth, attachment_rules, conversations
from lamb.database_manager import LambDatabaseManager
from tests.test_student_uploads import tutor

ROUTE = "/creator/admin/org-admin/settings/media"
QUESTION = "Which subject does the example discuss?"


@pytest.fixture(scope="module")
def school():
    import main

    db, tag = LambDatabaseManager(), uuid.uuid4().hex[:8]
    org = db.create_organization(f"creator-files-{tag}", "Teaching", config={
        "features": {"creator_uploads": True}, "upload_limit_bytes": 64 * 1024})
    other = db.create_organization(f"elsewhere-{tag}", "Elsewhere", config={})
    people = {}
    for name in ("teacher", "other"):
        email = f"{name}-{tag}@example.invalid"
        db.create_creator_user(user_email=email, user_name=name, password="a-password-0123456789",
                               organization_id=org if name == "teacher" else other)
        user = db.get_creator_user_by_email(email)
        people[name] = {"Authorization": "Bearer " + auth.create_token(
            {"sub": str(user["id"]), "email": email, "role": "user"})}
        if name == "teacher":
            db.assign_organization_role(org, user["id"], "admin")
    email = f"teacher-{tag}@example.invalid"
    aid = tutor(db, org, email, "Answers", True)
    blind = tutor(db, org, email, "Text", False)
    return dict(client=TestClient(main.app), db=db, org=org, aid=aid,
                url=f"/creator/assistant/{aid}/chat", blind=f"/creator/assistant/{blind}/chat", **people)


@pytest.fixture()
def calls(monkeypatch):
    mock = AsyncMock(return_value={"choices": [{"message": {"content": "Received."}}]})
    monkeypatch.setattr(proxy, "run_lamb_assistant", mock)
    return mock


def send(school, *files, body=None, user="teacher", assistant="url"):
    if body is None:
        body = {"messages": [{"role": "user", "content": QUESTION}]}
    return school["client"].post(school[assistant] + "/completions", headers=school[user],
                                 data={"payload": json.dumps(body)}, files=[("files", item) for item in files])


def pdf():
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject as Name
    writer = PdfWriter()
    page = writer.add_blank_page(360, 360)
    font = DictionaryObject({Name("/Type"): Name("/Font"), Name("/Subtype"): Name("/Type1"),
                             Name("/BaseFont"): Name("/Helvetica")})
    page[Name("/Resources")] = DictionaryObject({Name("/Font"): DictionaryObject({Name("/F1"): font})})
    data = DecodedStreamObject()
    data.set_data(b"BT /F1 14 Tf 50 180 Td (Study trees.) Tj ET")
    page[Name("/Contents")] = data
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


def test_creator_documents_are_temporary_and_keep_the_question_last(school, calls, tmp_path, monkeypatch):
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    result = send(school, ("../fieldwork.txt", b"forest"), ("notes.md", b"# Maple"),
                  ("data.csv", b"tree,count\noak,2"), ("items.json", b'{"tree": "elm"}'), ("chapter.pdf", pdf()))
    assert result.status_code == 200, result.text
    sent = calls.call_args.kwargs["request"]["messages"]
    assert len(sent) == 2 and sent[-1] == {"role": "user", "content": QUESTION}
    docs = sent[0]["content"]
    assert "../" not in docs and all(term in docs for term in (
        "fieldwork.txt", "forest", "# Maple", "oak,2", '"elm"', "Study trees."))
    assert not list(tmp_path.iterdir())
    cid = result.json()["chat_id"]
    old = school["client"].get(f"/creator/chats/{cid}", headers=school["teacher"]).json()
    assert [m["content"] for m in old["messages"]] == [QUESTION, "Received."]
    assert "fieldwork" not in json.dumps(old) and "forest" not in json.dumps(old)
    again = school["client"].post(school["url"] + "/completions", headers=school["teacher"],
                                  json={"chat_id": cid, "messages": [{"role": "user", "content": "Now?"}]})
    assert again.status_code == 200
    assert [m["content"] for m in calls.call_args.kwargs["request"]["messages"]] == [QUESTION, "Received.", "Now?"]


def test_picture_uses_assistant_capabilities(school, calls):
    data = b"\x89PNG\r\n\x1a\n" + b"example"
    result = send(school, ("leaf.png", data), assistant="blind")
    assert result.status_code == 422 and result.json()["detail"]["code"] == "noPictures"
    calls.assert_not_awaited()
    result = send(school, ("leaf.png", data), ("caption.txt", b"Spring"))
    assert result.status_code == 200, result.text
    sent = calls.call_args.kwargs["request"]["messages"]
    assert "Spring" in sent[0]["content"] and sent[-1]["content"][0]["text"] == QUESTION
    assert sent[-1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    history = school["client"].get("/creator/chats/" + result.json()["chat_id"], headers=school["teacher"]).text
    assert "base64" not in history and "leaf.png" not in history


@pytest.mark.parametrize(("name", "data", "status", "code"), [
    ("file.exe", b"No", 415, "fileType"), ("bad.txt", b"\xff", 415, "fileType"),
    ("fake.pdf", b"Hello", 415, "fileType"), ("program.md", b"a\x00b", 415, "fileType"),
    ("data.json", b'{"unclosed"', 415, "fileType"), ("blank.csv", b" ", 422, "noText"),
    ("empty.docx", b"", 415, "fileType"), ("large.txt", b"x" * 65537, 413, "tooLarge"),
])
def test_bad_files_are_refused_before_saving_anything(school, calls, name, data, status, code, monkeypatch):
    monkeypatch.setattr(proxy.chats_service, "add_user_message_and_create_if_needed", lambda **kw: pytest.fail("saved"))
    result = send(school, (name, data))
    assert result.status_code == status and result.json()["detail"]["code"] == code
    calls.assert_not_awaited()


def test_access_and_count_are_checked_before_documents_are_parsed(school, calls, monkeypatch):
    monkeypatch.setattr(conversations, "document_preview", lambda *args: pytest.fail("parsed"))
    assert school["client"].get(school["url"] + "/attachments", headers=school["other"]).status_code == 403
    assert send(school, ("note.txt", b"Hi"), user="other").status_code == 403
    refused = send(school, *[("note.txt", b"Hi")] * 6)
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "tooManyFiles"
    assert send(school, ("note.txt", b"Hi"), body={"messages": []}).status_code == 422
    calls.assert_not_awaited()


def test_disabled_and_changed_policy_prevent_processing(school, calls, monkeypatch):
    client, db, org = school["client"], school["db"], school["org"]
    original = db.get_organization_by_id(org)["config"]
    first = client.get(school["url"] + "/attachments", headers=school["teacher"]).json()
    assert first["enabled"] and first["limit_bytes"] == 65536 and first["pictures"]
    try:
        def revoke(*args):
            db.update_organization_config(org, {**original, "features": {"student_uploads": True}})
            return "Text"

        monkeypatch.setattr(conversations, "document_preview", revoke)
        result = send(school, ("book.txt", b"Page"))
        assert result.status_code == 403 and result.json()["detail"]["code"] == "uploadsOff"
        monkeypatch.setattr(conversations, "document_preview", lambda *args: pytest.fail("parsed"))
        assert send(school, ("book.txt", b"Page")).status_code == 403
        calls.assert_not_awaited()
        enabled = client.put(ROUTE, headers=school["teacher"], json={"creator_uploads_enabled": True})
        assert enabled.status_code == 200 and enabled.json()["creator_uploads_enabled"]
        assert not enabled.json()["uploads_enabled"]
        assert client.put(ROUTE, headers=school["teacher"], json={}).json()["creator_uploads_enabled"]
    finally:
        db.update_organization_config(org, original)


def test_combined_bytes_and_extracted_text_are_bounded(school, calls, monkeypatch):
    monkeypatch.setattr(conversations, "MAX_BYTES_PER_CONVERSATION", 10)
    monkeypatch.setattr(conversations, "MAX_ATTACHED_TEXT", 4)
    assert send(school, ("a.md", b"abcdef"), ("b.txt", b"ghijk")).status_code == 413
    result = send(school, ("a.md", b"abcde"))
    assert result.status_code == 413 and result.json()["detail"]["code"] == "tooMuchText"
    calls.assert_not_awaited()


def test_site_and_assistant_can_each_lower_the_organizations_limit(school, calls):
    import config

    db, aid, client = school["db"], school["aid"], school["client"]
    system = db.get_organization_by_slug("lamb")
    admin = db.get_creator_user_by_email(config.LAMB_ADMIN_EMAIL)
    token = {"Authorization": "Bearer " + auth.create_token(
        {"sub": str(admin["id"]), "email": admin["email"], "role": "admin"})}
    with closing(db.get_connection()) as c, c:
        sql = f"UPDATE {db.table_prefix}assistants SET api_callback=? WHERE id=?"
        raw = c.execute(f"SELECT api_callback FROM {db.table_prefix}assistants WHERE id=?", (aid,)).fetchone()[0]
        c.execute(sql, (json.dumps({**json.loads(raw), "attachment_limit_bytes": 6}), aid))
    try:
        assert send(school, ("a.md", b"abcdefg")).status_code == 413
        url = school["url"] + "/attachments"
        assert client.get(url, headers=school["teacher"]).json()["limit_bytes"] == 6
        site = {"sites": [], "max_upload_bytes": 3}
        assert client.put(ROUTE + "/site", headers=school["teacher"], json=site).status_code == 403
        assert client.put(ROUTE + "/site", headers=token, json=site).status_code == 200
        assert client.get(url, headers=school["teacher"]).json()["limit_bytes"] == 3
        assert send(school, ("a.md", b"abcd")).status_code == 413
        calls.assert_not_awaited()
        assert send(school, ("a.md", b"abc")).status_code == 200
    finally:
        db.update_organization_config(system["id"], system["config"])
        with closing(db.get_connection()) as c, c:
            c.execute(sql, (raw, aid))


@pytest.mark.parametrize("value", [0, -1, 0.1, True, None, "2048", 52428801])
def test_bad_assistant_limit(value):
    with pytest.raises(attachment_rules.InvalidAttachmentLimit):
        attachment_rules.validate_limit({"attachment_limit_bytes": value})
