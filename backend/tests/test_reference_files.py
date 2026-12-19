"""Private PDF, DOCX and image sources, from upload through prompt construction and deletion."""
import base64
import io
import json
from types import SimpleNamespace
from urllib.parse import quote

import docx
import pytest
from fastapi import HTTPException
from PIL import Image

from lamb import creator_files, reference_files, uploaded_files
from lamb.completions.main import process_completion_request
from lamb.completions.pps.simple_augment import prompt_processor
from lamb.completions.rag.single_file_rag import rag_processor
from tests.test_admin_keys import place
from tests.test_personal_files import space, request, inventory, bind


@pytest.fixture
def lesson(space, monkeypatch, tmp_path):
    monkeypatch.setattr(reference_files, "ROOT", tmp_path.parent / (tmp_path.name + "-sources"))
    return space


def upload(lesson, name, data):
    return lesson["client"].post("/creator/files/upload", files={"file": (name, data)}, headers=lesson["headers"])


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


def word():
    doc = docx.Document()
    doc.add_paragraph("Study trees.")
    stream = io.BytesIO()
    doc.save(stream)
    return stream.getvalue()


def picture(fmt="PNG"):
    stream = io.BytesIO()
    Image.new("RGB", (4, 3), "green").save(stream, format=fmt)
    return stream.getvalue()


def test_temporary_reader_failure_does_not_publish_an_empty_reference(lesson, monkeypatch):
    from unittest.mock import Mock
    gate = Mock()
    gate.acquire.return_value = False
    monkeypatch.setattr(reference_files.attachment_text, "_WORKERS", gate)
    raw = pdf()
    name = "forests.pdf"
    busy = upload(lesson, name, raw)
    assert busy.status_code == 503 and "try again" in busy.json()["detail"]
    assert name not in inventory(lesson)
    gate.acquire.return_value = True
    second = upload(lesson, name, raw)
    assert second.status_code in (200, 201)
    preview = request(lesson, "content", second.json()["path"], params={"preview": True})
    assert preview.text == "Study trees."


def source(lesson, ref, vision=False):
    return SimpleNamespace(owner=lesson["user"]["email"], id=lesson["assistants"]["draft"],
                           system_prompt="Teach.", prompt_template="Source {context}\n{user_input}",
                           metadata=json.dumps({"file_path": ref, "rag_processor": "single_file_rag",
                                                "capabilities": {"vision": vision}}))


def prepare(assistant, context, messages):
    plugin = {"rag_processor": "single_file_rag", "prompt_processor": "simple_augment"}
    return process_completion_request({"messages": messages}, assistant, plugin, context,
                                      {"simple_augment": prompt_processor})


@pytest.mark.parametrize(("name", "make"), [("arbres #3.pdf", pdf), ("unit.DOCX", word)])
def test_extract_once_keep_private_and_remove_both_parts(lesson, name, make, monkeypatch):
    data = make()
    result = upload(lesson, name, data)
    assert result.status_code in (200, 201), result.text
    ref = result.json()["path"]
    uid = lesson["user"]["id"]
    assert ref == f"{uid}/sources/{name}"
    assert not (lesson["folder"] / name).exists()
    assert lesson["client"].get("/static/public/" + quote(ref)).status_code == 404
    assert inventory(lesson)[name]["kind"] == "document"
    assert result.json() in request(lesson, "list").json()
    path = uploaded_files.owned_document(ref, uid)
    monkeypatch.setattr(reference_files.attachment_text, "extract", lambda *a: pytest.fail("read again"))
    assert request(lesson, "content", ref).content == data
    preview = request(lesson, "content", ref, params={"preview": True})
    assert preview.text == "Study trees." and "no-store" in preview.headers["cache-control"]
    for who in ("orgadmin", "stranger", "system"):
        assert request(lesson, "content", ref, who).status_code == 404
        assert request(lesson, "delete", ref, who).status_code == 404
    for _ in range(2):
        assistant = source(lesson, ref)
        rag = rag_processor([], assistant)
        assert rag["sources"][0]["title"] == name
        assert rag["context"] == "Study trees."
        result = prepare(assistant, rag, [{"role": "user", "content": "Question"}])
        assert "Study trees." in result[-1]["content"] and "Question" in result[-1]["content"]
    bind(lesson, ref)
    assert inventory(lesson)[name]["in_use"]
    assert request(lesson, "delete", ref).status_code == 409
    bind(lesson)
    assert request(lesson, "delete", ref).status_code in (200, 204)
    assert not path.parent.exists()
    with pytest.raises(HTTPException) as unavailable:
        rag_processor([], assistant)
    assert unavailable.value.status_code == 422


@pytest.mark.parametrize(("fmt", "ext", "mime"), [
    ("PNG", "png", "png"), ("JPEG", "jpg", "jpeg"), ("WEBP", "webp", "webp"), ("GIF", "gif", "gif")
])
def test_image_is_only_sent_with_vision_and_preserves_a_students_picture(lesson, fmt, ext, mime):
    name = "leaf." + ext
    data = picture(fmt)
    response = upload(lesson, name, data)
    assert response.status_code in (200, 201), response.text
    ref = response.json()["path"]
    assert inventory(lesson)[name]["kind"] == "image"
    assert request(lesson, "content", ref, params={"preview": True}).content == data
    assert request(lesson, "content", ref, "stranger").status_code == 404
    assert upload(lesson, name, data).status_code == 409
    assert response.json() in request(lesson, "list").json()
    blind = source(lesson, ref)
    with pytest.raises(HTTPException) as denied:
        uploaded_files.validate_file_binding(blind.metadata, blind.owner)
    assert denied.value.status_code == 422
    with pytest.raises(HTTPException):
        rag_processor([], blind)
    assistant = source(lesson, ref, True)
    uploaded_files.validate_file_binding(assistant.metadata, assistant.owner)
    rag = rag_processor([], assistant)
    assert "base64" not in repr(rag["sources"])
    student = {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}}
    content = [{"type": "text", "text": "Compare"}, student]
    original = json.dumps(content)
    messages = [{"role": "user", "content": content}]
    result = prepare(assistant, rag, messages)[-1]["content"]
    assert json.dumps(content) == original
    assert result[-2] == student
    assert result[-1]["image_url"]["url"] == f"data:image/{mime};base64,{base64.b64encode(data).decode()}"
    assert "Compare" in result[0]["text"]


def test_reject_broken_empty_mismatched_and_excessive_material(lesson, monkeypatch):
    assert upload(lesson, "broken.pdf", b"%PDF-1.6\ninvalid").status_code == 422
    assert upload(lesson, "word.docx", b"unrelated").status_code == 415
    assert upload(lesson, "tree.jpeg", picture()).status_code == 415
    assert upload(lesson, "drawing.png", b"").status_code == 413
    assert upload(lesson, "tree.pdf", b"\x89PNG\r\n\x1a\n").status_code == 415
    monkeypatch.setattr(reference_files, "MAX_CHARS", 2)
    assert upload(lesson, "tree.pdf", pdf()).status_code == 413
    assert not list(reference_files.sources(lesson["user"]["id"]))


def test_corrupt_source_fails_without_exposing_other_files(lesson):
    result = upload(lesson, "safe.pdf", pdf())
    ref = result.json()["path"]
    path = uploaded_files.owned_document(ref, lesson["user"]["id"])
    path.write_bytes(b"changed")
    assert request(lesson, "content", ref, params={"preview": True}).status_code == 422
    with pytest.raises(HTTPException):
        rag_processor([], source(lesson, ref))
    path.unlink()
    path.symlink_to(lesson["folder"] / "obsolete.json")
    assert request(lesson, "content", ref).status_code == 404
    assert "safe.pdf" not in inventory(lesson)


def test_connector_receives_the_original_image_on_the_last_question(lesson):
    from contextlib import closing

    data = picture()
    ref = upload(lesson, "tree.png", data).json()["path"]
    db, aid = lesson["db"], lesson["assistants"]["draft"]
    metadata = dict(rag_processor="single_file_rag", file_path=ref, connector="bypass",
                    llm="full-conversation-bypass", prompt_processor="simple_augment", capabilities={"vision": True})
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {db.table_prefix}assistants SET api_callback=?,prompt_template=? WHERE id=?",
                  (json.dumps(metadata), "Read {context}\n{user_input}", aid))
    question = {"messages": [{"role": "user", "content": "Which season?"}], "persist_chat": False}
    url = f"/creator/assistant/{aid}/chat/completions"
    response = lesson["client"].post(url, headers=lesson["headers"], json=question)
    assert response.status_code == 200, response.text
    result = response.json()["choices"][0]["message"]["content"]
    assert result.count(base64.b64encode(data).decode()) == 1 and "Which season?" in result
    metadata["capabilities"]["vision"] = False
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {db.table_prefix}assistants SET api_callback=? WHERE id=?", (json.dumps(metadata), aid))
    assert lesson["client"].post(url, headers=lesson["headers"], json=question).status_code == 422
