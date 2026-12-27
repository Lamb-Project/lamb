"""Tests for knowledge base commands."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from lamb_cli.main import app

runner = CliRunner()

SAMPLE_KBS = {
    "knowledge_bases": [
        {
            "id": "kb-1",
            "name": "Course Materials",
            "description": "Intro to CS readings",
            "is_owner": True,
            "is_shared": False,
        },
        {
            "id": "kb-2",
            "name": "Lab Notes",
            "description": "Weekly lab summaries",
            "is_owner": True,
            "is_shared": True,
        },
    ]
}

SAMPLE_KB_DETAIL = {
    "id": "kb-1",
    "name": "Course Materials",
    "description": "Intro to CS readings",
    "is_owner": True,
    "is_shared": False,
    "can_modify": True,
    "owner": "user1",
    "files": [
        {"id": "f-1", "filename": "chapter1.pdf", "size": 1024, "content_type": "application/pdf"},
        {"id": "f-2", "filename": "notes.txt", "size": 256, "content_type": "text/plain"},
    ],
}

SAMPLE_QUERY_RESULTS = {
    "results": [
        {"similarity": 0.95, "data": "Chapter 1 covers basic algorithms and data structures."},
        {"similarity": 0.82, "data": "Introduction to Big-O notation."},
    ]
}


class TestKbList:
    def test_list_table(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=SAMPLE_KBS)
        result = runner.invoke(app, ["kb", "list"])
        assert result.exit_code == 0
        assert "Course Materials" in result.output
        assert "Lab Notes" in result.output

    def test_list_json(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=SAMPLE_KBS)
        result = runner.invoke(app, ["kb", "list", "-o", "json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert len(data) == 2
        assert data[0]["name"] == "Course Materials"

    def test_list_plain(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=SAMPLE_KBS)
        result = runner.invoke(app, ["kb", "list", "-o", "plain"])
        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        assert len(lines) == 2
        assert "kb-1" in lines[0]


class TestKbListShared:
    def test_list_shared_table(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=SAMPLE_KBS)
        result = runner.invoke(app, ["kb", "list-shared"])
        assert result.exit_code == 0
        assert "Course Materials" in result.output

    def test_list_shared_json(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=SAMPLE_KBS)
        result = runner.invoke(app, ["kb", "list-shared", "-o", "json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert len(data) == 2


class TestKbGet:
    def test_get_table(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=SAMPLE_KB_DETAIL)
        result = runner.invoke(app, ["kb", "get", "kb-1"])
        assert result.exit_code == 0
        assert "Course Materials" in result.output
        # File count should show instead of full list
        assert "2" in result.output

    def test_get_json(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=SAMPLE_KB_DETAIL)
        result = runner.invoke(app, ["kb", "get", "kb-1", "-o", "json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["id"] == "kb-1"
        assert len(data["files"]) == 2

    def test_get_not_found(self, httpx_mock, mock_token):
        httpx_mock.add_response(status_code=404, json={"detail": "Not found"})
        result = runner.invoke(app, ["kb", "get", "kb-999"])
        assert result.exit_code != 0


class TestKbCreate:
    def test_create_success(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"kb_id": "kb-new", "name": "New KB", "status": "success"})
        result = runner.invoke(app, ["kb", "create", "New KB", "--description", "test", "-o", "json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout)["id"] == "kb-new"
        assert json.loads(httpx_mock.get_request().content) == {
            "name": "New KB", "description": "test"}


class TestKbUpdate:
    def test_update_name(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"message": "Updated"})
        result = runner.invoke(app, ["kb", "update", "kb-1", "--name", "Renamed KB"])
        assert result.exit_code == 0
        req = httpx_mock.get_request()
        body = json.loads(req.content)
        assert body["name"] == "Renamed KB"

    def test_update_no_fields_fails(self, mock_token):
        result = runner.invoke(app, ["kb", "update", "kb-1"])
        assert result.exit_code == 1

    def test_update_description(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"message": "Updated"})
        result = runner.invoke(app, ["kb", "update", "kb-1", "--description", "New desc"])
        assert result.exit_code == 0
        req = httpx_mock.get_request()
        body = json.loads(req.content)
        assert body["description"] == "New desc"


class TestKbDelete:
    def test_delete_with_confirm(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"message": "Deleted"})
        result = runner.invoke(app, ["kb", "delete", "kb-1", "--confirm"])
        assert result.exit_code == 0
        assert "deleted" in result.output.lower() or "Deleted" in result.output

    def test_delete_interactive_yes(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"message": "Deleted"})
        result = runner.invoke(app, ["kb", "delete", "kb-1"], input="y\n")
        assert result.exit_code == 0

    def test_delete_interactive_no(self, mock_token):
        result = runner.invoke(app, ["kb", "delete", "kb-1"], input="n\n")
        assert result.exit_code != 0


class TestKbShare:
    def test_share_enable(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"is_shared": True})
        result = runner.invoke(app, ["kb", "share", "kb-1", "--enable"])
        assert result.exit_code == 0
        assert "enabled" in result.output.lower()
        req = httpx_mock.get_request()
        body = json.loads(req.content)
        assert body["is_shared"] is True

    def test_share_disable(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"is_shared": False})
        result = runner.invoke(app, ["kb", "share", "kb-1", "--disable"])
        assert result.exit_code == 0
        assert "disabled" in result.output.lower()
        req = httpx_mock.get_request()
        body = json.loads(req.content)
        assert body["is_shared"] is False

    def test_share_no_flag_fails(self, mock_token):
        result = runner.invoke(app, ["kb", "share", "kb-1"])
        assert result.exit_code == 1


class TestKbQuery:
    def test_query_table(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=SAMPLE_QUERY_RESULTS)
        result = runner.invoke(app, ["kb", "query", "kb-1", "What is Big-O?"])
        assert result.exit_code == 0
        assert "0.95" in result.output

    def test_query_json(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=SAMPLE_QUERY_RESULTS)
        result = runner.invoke(app, ["kb", "query", "kb-1", "What is Big-O?", "-o", "json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert len(data) == 2

    def test_query_shows_where_a_passage_is_from(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"results": [
            {"similarity": 0.9, "data": "Text", "metadata": {"title": "Chapter 1", "filename": "c1.pdf"}}]})
        result = runner.invoke(app, ["kb", "query", "kb-1", "search text", "--top-k", "5", "-o", "plain"])
        assert result.exit_code == 0
        assert result.stdout.strip() == "0.9\tChapter 1\tText"
        assert json.loads(httpx_mock.get_request().content)["plugin_params"] == {"top_k": 5}


class TestKbDeleteFile:
    def test_delete_file_with_confirm(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"message": "File deleted"})
        result = runner.invoke(app, ["kb", "delete-file", "kb-1", "f-1", "--confirm"])
        assert result.exit_code == 0
        assert "deleted" in result.output.lower()

    def test_delete_file_interactive_yes(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"message": "File deleted"})
        result = runner.invoke(app, ["kb", "delete-file", "kb-1", "f-1"], input="y\n")
        assert result.exit_code == 0

    def test_delete_file_interactive_no(self, mock_token):
        result = runner.invoke(app, ["kb", "delete-file", "kb-1", "f-1"], input="n\n")
        assert result.exit_code != 0


def documents(*states, rebuild=None):
    """What LAMB says about a knowledge base with a document in each state."""
    rows = [{"item_id": f"i{n}", "title": f"D{n}", "status": state, "problem": None, "passage_count": n}
            for n, state in enumerate(states)]
    return {"id": "kb-1", "documents": rows, "rebuild": rebuild}


@pytest.fixture
def no_pause(monkeypatch):
    monkeypatch.setattr("lamb_cli.commands.kb.time.sleep", lambda seconds: None)


class TestKbDocuments:
    def test_add_named_items(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=documents("pending", "pending"))
        result = runner.invoke(app, ["kb", "add", "kb-1", "lib", "i0", "i1", "-o", "json"])
        assert result.exit_code == 0
        assert len(json.loads(result.stdout)["documents"]) == 2
        assert json.loads(httpx_mock.get_request().content) == {"library_id": "lib", "item_ids": ["i0", "i1"]}

    def test_add_a_whole_library(self, httpx_mock, mock_token):
        items = [{"id": f"i{n}"} for n in range(130)]
        httpx_mock.add_response(method="GET", json={"items": items[:100], "total": 130})
        httpx_mock.add_response(method="GET", json={"items": items[100:], "total": 130})
        httpx_mock.add_response(method="POST", json=documents("pending"), is_reusable=True)
        assert runner.invoke(app, ["kb", "add", "kb-1", "lib", "--all"]).exit_code == 0
        sent = [json.loads(request.content)["item_ids"] for request in httpx_mock.get_requests(method="POST")]
        assert [len(ids) for ids in sent] == [100, 30] and sent[1][-1] == "i129"

    def test_an_empty_library_or_no_choice(self, httpx_mock, mock_token):
        assert runner.invoke(app, ["kb", "add", "kb-1", "lib"]).exit_code == 1
        assert runner.invoke(app, ["kb", "add", "kb-1", "lib", "i0", "--all"]).exit_code == 1
        httpx_mock.add_response(method="GET", json={"items": [], "total": 0})
        assert runner.invoke(app, ["kb", "add", "kb-1", "lib", "--all"]).exit_code == 1

    def test_wait_until_ready(self, httpx_mock, mock_token, no_pause):
        httpx_mock.add_response(method="POST", json=documents("pending"))
        for state in ("importing", "processing", "ready"):
            httpx_mock.add_response(method="GET", json=documents(state))
        result = runner.invoke(app, ["kb", "add", "kb-1", "lib", "i0", "--wait", "-o", "plain"])
        assert result.exit_code == 0 and "ready" in result.stdout

    def test_wait_reports_a_failure_and_a_rebuild(self, httpx_mock, mock_token, no_pause):
        httpx_mock.add_response(json=documents("ready", rebuild=documents("processing")))
        httpx_mock.add_response(json=documents("ready", rebuild=documents("failed")))
        result = runner.invoke(app, ["kb", "wait", "kb-1"])
        assert result.exit_code == 1 and "1 documents failed" in result.output

    def test_wait_for_a_corrected_document(self, httpx_mock, mock_token, no_pause):
        def corrected(update):
            data = documents("ready")
            data["documents"][0]["update"] = update
            return data

        for state in ("running", None, "failed"):
            httpx_mock.add_response(json=corrected(state))
        assert runner.invoke(app, ["kb", "wait", "kb-1"]).exit_code == 0
        assert len(httpx_mock.get_requests()) == 2
        assert runner.invoke(app, ["kb", "wait", "kb-1"]).exit_code == 1

    def test_wait_gives_up(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=documents("processing"))
        result = runner.invoke(app, ["kb", "wait", "kb-1", "--timeout", "0"])
        assert result.exit_code == 1 and "still being prepared" in result.output

    def test_list_of_either_kind(self, httpx_mock, mock_token):
        httpx_mock.add_response(json=documents("ready"))
        assert "D0" in runner.invoke(app, ["kb", "documents", "kb-1", "-o", "plain"]).stdout
        httpx_mock.add_response(json={**SAMPLE_KB_DETAIL, "legacy": True})
        assert "chapter1.pdf" in runner.invoke(app, ["kb", "documents", "7", "-o", "plain"]).stdout

    def test_remove_passages_and_rebuild(self, httpx_mock, mock_token):
        httpx_mock.add_response(json={"status": "success"})
        assert "still in its library" in runner.invoke(app, ["kb", "remove", "kb-1", "i0", "-y"]).output
        httpx_mock.add_response(json={"total": 1, "passages": [{"position": 0, "first_page": 3, "text": "Mills"}]})
        assert runner.invoke(app, ["kb", "passages", "kb-1", "i0", "-o", "plain"]).stdout == "0\t3\tMills\n"
        httpx_mock.add_response(json=documents("ready"))
        assert runner.invoke(app, ["kb", "rebuild", "kb-1", "--passage-bytes", "600"]).exit_code == 0
        httpx_mock.add_response(json={"status": "success"})
        assert runner.invoke(app, ["kb", "rebuild", "kb-1", "--cancel"]).exit_code == 0
        sent = [(request.method, request.url.path.removeprefix("/creator/knowledgebases/kb/kb-1"))
                for request in httpx_mock.get_requests()]
        assert sent == [("DELETE", "/documents/i0"), ("GET", "/documents/i0/passages"), ("POST", "/rebuild"),
                        ("DELETE", "/rebuild")]


@pytest.mark.parametrize("command", ["upload", "ingest", "plugins", "query-plugins", "jobs", "status"])
def test_nothing_writes_to_the_old_kb_server(command):
    assert runner.invoke(app, ["kb", command, "--help"]).exit_code != 0
    assert runner.invoke(app, ["job", "--help"]).exit_code != 0
