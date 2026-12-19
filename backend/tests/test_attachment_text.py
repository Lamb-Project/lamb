"""Bounded processing of office documents, including parser failure and cancellation."""
import io
import subprocess
from types import SimpleNamespace
import zipfile

import docx
import pytest

from lamb import attachment_text as reader
from tests.test_creator_attachments import pdf


def document():
    stream = io.BytesIO()
    doc = docx.Document()
    doc.add_paragraph("Biologia")
    doc.add_paragraph("Un roure a l’hivern")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "Llegenda"
    doc.save(stream)
    return stream.getvalue()


def test_pdf_and_docx_leave_only_the_requested_text():
    assert reader.extract("pdf", pdf(), 30) == "Study trees."
    assert reader.extract("pdf", pdf(), 5) == "Study"
    text = reader.extract("docx", document(), 200)
    assert text == "Biologia\nUn roure a l’hivern\nLlegenda"
    assert reader.extract("docx", document(), 14) == text[:14]


def test_empty_malformed_unsupported_and_over_limit():
    assert not reader.extract("zip", b"raw", 1)
    assert not reader.extract("docx", b"", 3)
    assert not reader.extract("pdf", b"%PDF-1.6\ninvalid", 100)
    assert not reader.extract("docx", b"PK\x03\x04broken", 100)
    assert not reader.extract("pdf", b"data", reader.MAX_CHARS + 1)


def test_compressed_budget_is_checked_before_word_parsing(monkeypatch):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as f:
        f.writestr("word/document.xml", b"123456789")
    monkeypatch.setattr(reader, "MAX_EXPANDED", 8)
    monkeypatch.setattr(docx, "Document", lambda *_: pytest.fail("parsed"))
    assert not list(reader._parts("docx", stream))


def test_child_does_not_inherit_the_application_environment(monkeypatch):
    monkeypatch.setenv("MODEL_API_KEY", "synthetic")
    calls = []

    def spy(command, **options):
        assert "-I" in command
        assert "MODEL_API_KEY" not in options["env"] and not options.get("shell")
        assert options["timeout"] == reader.TIMEOUT
        assert options["stderr"] == subprocess.DEVNULL
        assert options["input"] == b"example"
        calls.append(True)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(command, reader.TIMEOUT)
        return SimpleNamespace(returncode=1 if len(calls) == 2 else 0, stdout=b"contents")

    monkeypatch.setattr(reader.subprocess, "run", spy)
    with pytest.raises(reader.ReaderUnavailable):
        reader.extract("pdf", b"example", 4)
    assert not reader.extract("pdf", b"example", 4)
    assert reader.extract("pdf", b"example", 4) == "cont"
