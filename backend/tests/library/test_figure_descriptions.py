"""A description for a figure: who chooses the model, what it receives and what a teacher gets back."""
import json
import threading
from base64 import b64decode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import HTTPException

from lamb.knowledge import embeddings
from lamb.library import figure_descriptions, operations
from tests.library.polling import wait_for_ready
from tests.library.test_library_pdf import lesson

pytestmark = pytest.mark.asyncio


class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        state = self.server.state
        state["requests"].append({"path": self.path, "key": self.headers.get("Authorization"), **body})
        message = {"message": {"content": state["answer"]}}
        data = json.dumps(message if self.path == "/api/chat" else {"choices": [message]}).encode()
        self.send_response(state["status"])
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
    setup = {"library": {"figure_descriptions": {"provider": "openai", "model": "eyes"}},
             "small_fast_model": {"provider": "openai", "model": "fast"},
             "providers": {"openai": {"api_key": "synthetic", "base_url": address + "/v1"}, "ollama": {"base_url": address}}}
    server.state = {"requests": [], "status": 200, "answer": " A diagram of a [sand] filter.\nWater enters from above. ",
                    "setup": setup}
    monkeypatch.setattr(embeddings, "organization_of", lambda organization: {"config": {"setups": {"default": setup}}})
    yield server.state
    server.shutdown()
    server.server_close()


async def imported(client, library):
    response = await client.post(f"/libraries/{library['id']}/import/file",
                                 files={"file": ("guide.pdf", lesson().tobytes())},
                                 data={"plugin_name": "markitdown_plus_import", "title": "River guide"})
    item = response.json()["item_id"]
    assert await wait_for_ready(client, library["id"], item) == "ready"
    return item, operations.list_figures(library["id"], item)["figures"]


async def test_one_figure_and_its_text_go_to_the_model_that_was_chosen(client, library, provider):
    item, figures = await imported(client, library)
    assert not provider["requests"], "An import sends nothing"
    sand = next(row for row in figures if "sand filter" in row["description"])
    found = await operations.describe_figure(library["id"], item, sand["name"])
    assert found == {"name": sand["name"], "description": "A diagram of a (sand) filter. Water enters from above."}
    (request,) = provider["requests"]
    assert (request["path"], request["model"], request["key"]) == ("/v1/chat/completions", "eyes", "Bearer synthetic")
    words, picture = request["messages"][1]["content"]
    assert words["text"].startswith("Document: River guide\nCaption: Figure 1. The sand filter\nText around the figure:")
    before, after = words["text"].split("[HERE IS THE FIGURE]")
    assert "Water enters the filter from above." in before and "Clean water leaves below." in after
    assert "images/" not in words["text"] and "litres per second" not in words["text"]
    kind, data = picture["image_url"]["url"].split(";base64,")
    stored = operations.read(library["id"], item, f"content/images/{sand['name']}")
    with open(stored.path, "rb") as file:
        assert (kind, b64decode(data)) == ("data:image/png", file.read())
    # It is a suggestion: the document stays as it was.
    assert operations.list_figures(library["id"], item)["figures"] == figures


async def test_ollama_receives_the_picture_its_own_way(client, library, provider):
    provider["setup"]["library"]["figure_descriptions"] = {"provider": "ollama", "model": "llava"}
    item, figures = await imported(client, library)
    provider["answer"] = '"None".'
    found = await operations.describe_figure(library["id"], item, figures[0]["name"])
    assert found["description"] == "", "A decoration needs no words"
    (request,) = provider["requests"]
    assert (request["path"], request["model"], len(request["messages"][1]["images"])) == ("/api/chat", "llava", 1)
    provider["answer"] = "word " * 400
    long = (await operations.describe_figure(library["id"], item, figures[0]["name"]))["description"]
    assert len(long) <= 1000 and long.endswith("word…")
    operations.correct_item(library["id"], item, figures={figures[0]["name"]: long})


@pytest.mark.parametrize("chosen,status", [
    (None, 403), ({"provider": "", "model": "eyes"}, 403), ({"provider": "openai", "model": ""}, 403),
    ({"provider": "anthropic", "model": "eyes"}, 403)])
async def test_nothing_is_sent_until_a_model_is_chosen(client, library, provider, chosen, status):
    item, figures = await imported(client, library)
    # The permission for summaries is another one.
    provider["setup"]["library"] = {"document_summaries": True, "figure_descriptions": chosen}
    assert operations.list_figures(library["id"], item)["service"] is None
    with pytest.raises(HTTPException) as refused:
        await operations.describe_figure(library["id"], item, figures[0]["name"])
    assert refused.value.status_code == status and not provider["requests"]


async def test_problems_have_a_word_and_no_private_detail(client, library, provider):
    item, figures = await imported(client, library)
    name = figures[0]["name"]

    async def problem(figure=name):
        with pytest.raises(HTTPException) as found:
            await operations.describe_figure(library["id"], item, figure)
        return found.value.status_code, found.value.detail

    for status, expected in ((401, (422, "key_refused")), (404, (422, "model_missing")), (400, (422, "refused")),
                             (500, (503, "unavailable"))):
        provider["status"] = status
        assert await problem() == expected
    provider.update(status=200, answer=" ")
    assert await problem() == (422, "bad_answer")
    sent = len(provider["requests"])
    assert (await problem("other.png"))[0] == (await problem("../metadata.json"))[0] == 404
    provider["setup"]["providers"]["openai"]["enabled"] = False
    assert operations.list_figures(library["id"], item)["service"] == {"provider": "openai", "model": "eyes", "ready": False}
    assert await problem() == (422, "not_configured")
    assert len(provider["requests"]) == sent


async def test_a_model_is_tried_with_a_picture_before_it_is_chosen(provider):
    organization = embeddings.organization_of("7")

    async def trial(answer, status=200):
        provider.update(answer=answer, status=status)
        try:
            await figure_descriptions.check(organization, "openai", "eyes")
        except embeddings.EmbeddingError as error:
            return error.problem

    assert await trial("The number is 738.") is None
    assert provider["requests"][0]["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "738" not in json.dumps(provider["requests"][0]["messages"][0]) + provider["requests"][0]["messages"][1]["content"][0]["text"]
    assert await trial("I cannot see pictures.") == await trial("", 400) == "no_pictures"
    assert await trial("", 401) == "key_refused"
