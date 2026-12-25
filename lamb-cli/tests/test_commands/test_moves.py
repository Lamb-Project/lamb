"""An assistant leaves the old KB Server: lamb assistant move*, lamb kb move*."""

import json

import pytest
from typer.testing import CliRunner

from lamb_cli import moves
from lamb_cli.main import app

runner = CliRunner()


def state(to_copy=0, waiting=0, **more):
    files = [{"id": "1", "filename": "rivers.md", "status": "ready", "problem": None}]
    source = {"id": "7", "name": "Physics", "new_kb_id": "new", "files": files, "to_copy": to_copy, "waiting": waiting, "problem": None}
    return {"assistant_id": 3, "legacy": True, "sources": [source], "to_copy": to_copy, "can_go_back": False, **more}


def test_prepare_goes_on_until_it_is_ready(httpx_mock, mock_token, monkeypatch):
    monkeypatch.setattr(moves.time, "sleep", lambda seconds: None)
    for answer in (state(to_copy=4), state(waiting=1)):
        httpx_mock.add_response(method="POST", json=answer)
    for answer in (state(waiting=1), state()):
        httpx_mock.add_response(method="GET", json=answer)
    result = runner.invoke(app, ["assistant", "move-prepare", "3", "--wait", "-o", "plain"])
    assert result.exit_code == 0 and "rivers.md" in result.output and "new knowledge base new" in result.output
    assert {request.url.path for request in httpx_mock.get_requests(method="POST")} == {"/creator/assistant/3/move/prepare"}


def test_prepare_says_what_is_left(httpx_mock, mock_token):
    httpx_mock.add_response(method="POST", json=state(to_copy=4)["sources"][0])
    result = runner.invoke(app, ["kb", "move-prepare", "7", "--timeout", "0"])
    assert result.exit_code == 1 and "4 files are left" in result.output
    assert httpx_mock.get_request().url.path == "/creator/knowledgebases/kb/7/move"


@pytest.mark.parametrize("command, step, body", [
    (["move-switch", "3", "--accept-missing"], "switch", {"accept_missing": True}), (["move-back", "3"], "back", {})])
def test_switch_and_back_ask_first(httpx_mock, mock_token, command, step, body):
    assert runner.invoke(app, ["assistant", *command], input="n\n").exit_code == 1
    assert not httpx_mock.get_requests()
    httpx_mock.add_response(json=state())
    assert runner.invoke(app, ["assistant", *command, "-y"]).exit_code == 0
    request = httpx_mock.get_request()
    assert request.url.path == f"/creator/assistant/3/move/{step}" and json.loads(request.content) == body


def test_show(httpx_mock, mock_token):
    missing = {"kind": "file", "id": "x", "name": "map.png", "problem": "picture"}
    httpx_mock.add_response(json=state(sources=[missing]))
    result = runner.invoke(app, ["assistant", "move", "3", "-o", "plain"])
    assert "map.png" in result.output and "picture" in result.output
    httpx_mock.add_response(json=state(legacy=False, sources=[], can_go_back=True))
    assert "can go back" in runner.invoke(app, ["assistant", "move", "3"]).output
