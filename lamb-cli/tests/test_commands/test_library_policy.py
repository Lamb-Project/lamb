"""Exercise the installed CLI entry point so permission errors reach the terminal."""
import sys

import pytest

from lamb_cli.client import LambClient
from lamb_cli.main import _cli


@pytest.mark.parametrize(("action", "name"), [
    ("upload", "simple_import"),
    ("import-url", "url_import"),
    ("import-youtube", "youtube_transcript_import"),
])
def test_plugin_denial_shows_name_and_org_hint(action, name, httpx_mock, tmp_path,
                                              mock_token, mock_server_url, monkeypatch, capsys):
    httpx_mock.add_response(
        method="POST", url=f"{mock_server_url}/creator/libraries/lib/{action}", status_code=403,
        json={"detail": f"Import plugin '{name}' is disabled for this organization. "
                        "Ask your organization administrator to check allowed_import_plugins."},
    )
    if action == "upload":
        sample = tmp_path / "reading.txt"
        sample.write_text("test")
        args = [str(sample), "--plugin", name]
    else:
        args = ["--url", "https://example.invalid"]
    monkeypatch.setattr(sys, "argv", ["lamb", "library", action, "lib", *args])
    with pytest.raises(SystemExit) as exc:
        _cli()
    assert exc.value.code != 0
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert name in output and "allowed_import_plugins" in output
    assert "Import started" not in output and "Uploaded" not in output


def test_upload_says_when_the_document_was_already_there(tmp_path, mock_token, mock_server_url, monkeypatch, capsys):
    answers = iter([{"item_id": "i1"}, {"item_id": "i2", "already_present": True}])
    monkeypatch.setattr(LambClient, "post_multipart_form", lambda *_args, **_options: next(answers))
    files = [tmp_path / name for name in ("new.md", "same.md")]
    for file in files:
        file.write_text("synthetic")
    monkeypatch.setattr(sys, "argv", ["lamb", "library", "upload", "lib", *map(str, files)])
    with pytest.raises(SystemExit) as exc:
        _cli()
    assert not exc.value.code
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "new.md → item i1\n" in output and "same.md → item i2 (already in this library)" in output
    assert "Uploaded 1 file to library lib." in output


@pytest.mark.parametrize("options,sent", [
    (["--title", "Mills"], {"title": "Mills"}), (["--summary", ""], {"summary": ""}),
    (["--figure", "img_001.png", "--description", ""], {"figures": {"img_001.png": ""}}),
    (["--figure", "img_001.png", "--original"], {"figures": {"img_001.png": None}}),
    ([], None), (["--figure", "img_001.png"], None), (["--description", "x"], None),
])
def test_correct_a_document(options, sent, mock_token, mock_server_url, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(LambClient, "put", lambda _self, path, **body: calls.append((path, body["json"])) or {})
    monkeypatch.setattr(sys, "argv", ["lamb", "library", "update-item", "lib", "one", *options])
    with pytest.raises(SystemExit) as exc:
        _cli()
    assert bool(exc.value.code) == (sent is None)
    assert calls == ([] if sent is None else [("/creator/libraries/lib/items/one", sent)])
