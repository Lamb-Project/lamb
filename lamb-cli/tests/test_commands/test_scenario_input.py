"""Fast validation for test-case inputs, before contacting the Creator API."""
import json
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from lamb_cli.main import app


@pytest.mark.parametrize("args", [
    ["add", "3", " ", "--message", "hello"],
    ["add", "3", "Test", "--message", "  "],
    ["add", "3", "Test", "--messages", "{"],
    ["add", "3", "Test", "--messages", "{}"],
    ["add", "3", "Test", "--messages", '[{"role":[],"content":"Hi"}]'],
    ["add", "3", "Test", "--messages-file", "does-not-exist.json"],
    ["update", "3", "case", "--message", " "],
    ["update", "3", "case", "--title", " "],
    ["run", "3", "--case", ""],
    ["run", "3", "--scenario", "  "],
])
def test_bad_inputs_do_not_call_creator(args):
    with patch("lamb_cli.commands.test.get_client") as client:
        result = CliRunner().invoke(app, ["test", *args])
        assert result.exit_code == 1, (result.output, result.exception)
        assert "Traceback" not in result.output
        client.assert_not_called()


def test_utf8_file_messages_reach_creator(tmp_path):
    messages = [{"role": "user", "content": "Què és un roure?"}]
    path = tmp_path / "ca.json"
    path.write_text(json.dumps(messages, ensure_ascii=False), encoding="utf-8")
    with patch("lamb_cli.commands.test.get_client") as client:
        post = client.return_value.__enter__.return_value.post
        post.return_value = {"id": "test", "title": "Botànica"}
        result = CliRunner().invoke(app, ["test", "add", "3", "Botànica", "--messages-file", str(path)])
        assert result.exit_code == 0, (result.output, result.exception)
        assert post.call_args.kwargs["json"]["messages"] == messages
