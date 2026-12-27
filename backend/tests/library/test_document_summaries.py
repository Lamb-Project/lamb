"""The summary of a document: who allows it, what is sent and where, and what a failure leaves."""
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import pytest_asyncio
from fastapi import HTTPException

from lamb.knowledge import completion, embeddings
from lamb.knowledge.search import Found, Hit
from lamb.library import operations, summaries
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import DocumentSummary
from tests.library.polling import wait_for_ready

pytestmark = pytest.mark.asyncio
WORDS = "The water samples of the river fieldwork.\nThey reach the laboratory within four hours."


class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        state = self.server.state
        state["requests"].append({"path": self.path, **body})
        status = state["status"].pop(0) if state["status"] else 200
        message = {"message": {"content": state["answer"]}}
        answer = message if self.path == "/api/chat" else {"choices": [message]}
        data = json.dumps(answer if status == 200 else {"error": "private detail"}).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def provider(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    setup = {"library": {"document_summaries": True}, "small_fast_model": {"provider": "openai", "model": "fast"},
             "global_default_model": {"provider": "openai", "model": "expensive"},
             "providers": {"openai": {"api_key": "synthetic", "base_url": address + "/v1"},
                           "ollama": {"base_url": address, "context_windows": {"local": 8192}}}}
    server.state = {"requests": [], "status": [], "answer": WORDS, "setup": setup}
    monkeypatch.setattr(embeddings, "organization_of", lambda organization: {"config": {"setups": {"default": setup}}})
    monkeypatch.setattr(summaries, "RETRY_SECONDS", (0, 0))
    monkeypatch.setattr(summaries, "POLL_SECONDS", 0.05)
    yield server.state
    server.shutdown()
    server.server_close()


@pytest_asyncio.fixture
async def queue(provider):
    await summaries.start()
    yield
    await summaries.stop()


async def document(client, library, text="Deliver within four hours."):
    response = await client.post(f"/libraries/{library['id']}/import/file", files={"file": ("a.md", text.encode())},
                                 data={"plugin_name": "simple_import", "title": "Protocol"})
    item = response.json()["item_id"]
    assert await wait_for_ready(client, library["id"], item) == "ready"
    return item


async def written(library, item):
    limit = time.monotonic() + 15
    while (found := operations.get_item(library["id"], item)["summary"]) and found["status"] == "pending":
        assert time.monotonic() < limit, found
        await asyncio.sleep(0.05)
    return found


async def test_one_request_for_each_document(client, library, queue, provider):
    item = await document(client, library)
    assert await written(library, item) == {"status": "ready", "text": WORDS, "corrected": False, "problem": None}
    (request,) = provider["requests"]
    assert (request["path"], request["model"]) == ("/v1/chat/completions", "fast")
    assert request["messages"][1]["content"] == "Title: Protocol\n\nDeliver within four hours."
    # The summary is kept with an exported Library.
    copy = operations.import_library("org-copy", operations.export_library(library["id"]), "copy.zip")["library_id"]
    (row,) = operations.list_items(copy)["items"]
    assert operations.get_item(copy, row["id"])["summary"]["text"] == WORDS and len(provider["requests"]) == 1


@pytest.mark.parametrize("setting", [None, False, "yes"])
async def test_nothing_is_sent_unless_the_administrator_allowed_it(client, library, queue, provider, setting):
    provider["setup"]["library"] = {} if setting is None else {"document_summaries": setting}
    item = await document(client, library)
    await asyncio.sleep(0.3)
    assert operations.get_item(library["id"], item)["summary"] is None
    with pytest.raises(HTTPException) as refused:
        operations.summarize(library["id"], item)
    assert refused.value.status_code == 403
    # A teacher can write it without any model.
    operations.correct_item(library["id"], item, summary=" About water. ")
    assert operations.get_item(library["id"], item)["summary"] == {
        "status": "ready", "text": "About water.", "corrected": True, "problem": None}
    operations.correct_item(library["id"], item, summary="")
    assert operations.get_item(library["id"], item)["summary"] is None
    assert not provider["requests"]


async def test_a_permission_withdrawn_stops_what_was_waiting(client, library, provider):
    item = await document(client, library)
    provider["setup"]["library"] = {}
    assert summaries._claim() == {} and summaries._claim() is None
    assert operations.get_item(library["id"], item)["summary"] is None and not provider["requests"]


@pytest.mark.parametrize("chosen", [{}, {"provider": "openai", "model": ""}, {"provider": "anthropic", "model": "x"}])
async def test_without_a_fast_model_no_other_is_used(client, library, queue, provider, chosen):
    provider["setup"]["small_fast_model"] = chosen
    item = await document(client, library)
    found = await written(library, item)
    assert (found["status"], found["problem"], found["text"]) == ("failed", "not_configured", "")
    assert not provider["requests"]
    provider["setup"]["small_fast_model"] = {"provider": "openai", "model": "fast"}
    assert operations.summarize(library["id"], item)["summary"]["status"] == "pending"
    assert (await written(library, item))["text"] == WORDS


@pytest.mark.parametrize("answers,problem,calls", [
    ([500, 500, 500], "unavailable", 3), ([401], "key_refused", 1), ([404], "model_missing", 1), ([500], None, 2)])
async def test_a_failure_leaves_the_document_and_can_be_repeated(client, library, queue, provider, answers, problem, calls):
    provider["status"] = list(answers)
    item = await document(client, library)
    found = await written(library, item)
    assert (found["problem"], len(provider["requests"])) == (problem, calls)
    assert {request["model"] for request in provider["requests"]} == {"fast"}
    assert "four hours" in operations.read(library["id"], item, "content/full.md").body.decode()


async def test_a_long_document_is_read_in_parts(client, library, queue, provider, monkeypatch):
    monkeypatch.setattr(summaries, "PART_CHARS", 1000)
    provider["answer"] = "Short note."
    item = await document(client, library, "Water. " * 400)
    assert (await written(library, item))["text"] == "Short note."
    sent = [request["messages"][1]["content"] for request in provider["requests"]]
    assert len(sent) == 4 and "Part 3 of 3" in sent[2] and sent[3] == "Title: Protocol\n\n" + "\n\n".join(["Short note."] * 3)
    monkeypatch.setattr(summaries, "MAX_PARTS", 2)
    operations.summarize(library["id"], item)
    found = await written(library, item)
    assert (found["problem"], found["text"]) == ("too_long", "Short note."), "The earlier one stays"


async def test_a_local_model_receives_what_fits_in_its_window(client, library, queue, provider):
    provider["setup"]["small_fast_model"] = {"provider": "ollama", "model": "local"}
    item = await document(client, library, "Water. " * 3000)
    assert (await written(library, item))["text"] == WORDS
    assert {request["options"]["num_ctx"] for request in provider["requests"]} == {8192}
    assert len(provider["requests"]) == 3 and all(len(r["messages"][1]["content"]) < 12500 for r in provider["requests"])


async def test_what_the_teacher_wrote_wins_over_a_late_answer(client, library, provider):
    item = await document(client, library)
    job = summaries._claim()
    operations.correct_item(library["id"], item, summary="Mine")
    await summaries._prepare(job)
    assert operations.get_item(library["id"], item)["summary"]["text"] == "Mine"
    operations.delete_item(library["id"], item)
    with get_session_direct() as db:
        assert db.get(DocumentSummary, item) is None


async def test_the_assistant_reads_each_summary_once(monkeypatch):
    def hit(item, text, summary):
        return Hit("kb", item, "lib", f"Title {item}", text, 0.5, [], 2, 2, 0, "", None, None, summary)

    async def search(*_):
        return Found([hit("a", "One", WORDS), hit("b", "Two", None), hit("a", "Three", WORDS)])

    monkeypatch.setattr(completion, "search", search)
    context = (await completion.retrieve(["kb"], "?", 3, None))["context"]
    assert context == (f"[About Title a]\n{WORDS}\n\n[Source: Title a, p. 2]\nOne\n\n"
                       "[Source: Title b, p. 2]\nTwo\n\n[Source: Title a, p. 2]\nThree")


async def test_a_corrected_figure_retires_what_a_model_wrote(client, library, provider):
    item = await document(client, library, "Samples: ![40 samples](images/img_001.png)")
    await summaries._prepare(summaries._claim())
    folder = operations.content_service.get_item_base_path("org-test", library["id"], item) / "content" / "images"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "img_001.png").write_bytes(b"synthetic")

    def correct(**changes):
        return operations.correct_item(library["id"], item, **changes)["summary"]

    assert correct(title="Samples")["text"] == WORDS
    gone = correct(figures={"img_001.png": "14 samples"})
    assert gone == {"status": "failed", "text": "", "corrected": False, "problem": "outdated"}
    assert len(provider["requests"]) == 1 and summaries._claim() is None, "Nobody asked for another one"

    # One that is being written has the earlier text, so its answer does not count.
    operations.summarize(library["id"], item)
    early = summaries._claim()
    assert correct(figures={"img_001.png": "15 samples"})["status"] == "pending"
    await summaries._prepare(early)
    assert operations.get_item(library["id"], item)["summary"]["text"] == ""
    await summaries._prepare(summaries._claim())
    assert "15 samples" in provider["requests"][-1]["messages"][1]["content"]
    # What a teacher wrote stays.
    correct(summary="Mine")
    assert correct(figures={"img_001.png": "16 samples"})["text"] == "Mine"


@pytest.mark.parametrize("answers", [[200, 200], [401, 200]])
async def test_a_late_answer_does_not_close_a_newer_request(client, library, provider, answers):
    item = await document(client, library)
    first = summaries._claim()
    operations.summarize(library["id"], item)
    assert summaries._claim() is None, "The first one serves both"
    operations.correct_item(library["id"], item, summary="Mine")
    operations.summarize(library["id"], item)
    second = summaries._claim()
    provider["status"] = list(answers)
    await summaries._prepare(first)
    assert operations.get_item(library["id"], item)["summary"]["status"] == "pending"
    provider["answer"] = "The second one."
    await summaries._prepare(second)
    assert operations.get_item(library["id"], item)["summary"]["text"] == "The second one."


async def test_the_text_goes_only_to_the_model_that_the_teacher_saw(client, library, provider):
    item = await document(client, library)
    await summaries._prepare(summaries._claim())
    seen, sent = {"provider": "openai", "model": "fast"}, len(provider["requests"])
    provider["setup"]["small_fast_model"] = {"provider": "openai", "model": "other"}
    with pytest.raises(HTTPException) as refused:
        operations.summarize(library["id"], item, seen)
    assert (refused.value.status_code, refused.value.detail) == (409, "recipient_changed")
    # The administrator changes it while the request waits.
    provider["setup"]["small_fast_model"] = dict(seen)
    operations.summarize(library["id"], item, seen)
    provider["setup"]["small_fast_model"] = {"provider": "openai", "model": "other"}
    await summaries._prepare(summaries._claim())
    found = operations.get_item(library["id"], item)["summary"]
    assert (found["problem"], found["text"], len(provider["requests"])) == ("recipient_changed", WORDS, sent)
    operations.summarize(library["id"], item, {"provider": "openai", "model": "other"})
    await summaries._prepare(summaries._claim())
    assert provider["requests"][-1]["model"] == "other"


async def test_a_passage_on_two_pages_names_both(monkeypatch):
    def hit(first, last):
        return Hit("kb", "a", "lib", "Rivers", "The gate opens at 8:40.", 0.5, [], first, last, 0, "", None, None)

    async def search(*_):
        return Found([hit(12, 13), hit(14, 14), hit(None, None)])

    monkeypatch.setattr(completion, "search", search)
    found = await completion.retrieve(["kb"], "?", 3, None)
    assert [source["title"] for source in found["sources"]] == ["Rivers, pp. 12–13", "Rivers, p. 14", "Rivers"]
    assert [(source.get("page"), source.get("last_page")) for source in found["sources"]] == [(12, 13), (14, 14), (None, None)]
    assert found["context"].startswith("[Source: Rivers, pp. 12–13]\n")


async def test_each_passage_says_its_chapter(monkeypatch):
    def hit(text, headings):
        return Hit("kb", "a", "lib", "Rivers", text, 0.5, headings, 9, 9, 0, "", None, None)

    async def search(*_):
        return Found([hit("Wear boots.", ["C03. Fieldwork", "Safety [rules]\n1"]),
                      hit("## [Tools](x.md)\n\nA net.", ["C03. Fieldwork", "Tools"]), hit("# Notes\n\nNone.", ["Notes"])])

    monkeypatch.setattr(completion, "search", search)
    context = (await completion.retrieve(["kb"], "?", 3, None))["context"]
    assert context == ("[Source: Rivers, p. 9]\n[Section: C03. Fieldwork > Safety rules 1]\nWear boots.\n\n"
                       "[Source: Rivers, p. 9]\n[Section: C03. Fieldwork]\n## [Tools](x.md)\n\nA net.\n\n"
                       "[Source: Rivers, p. 9]\n# Notes\n\nNone.")
