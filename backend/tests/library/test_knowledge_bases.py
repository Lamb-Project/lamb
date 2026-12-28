"""A document goes from the Library to an answerable passage. Real files and database, a local model stand-in."""
import asyncio
import json
import re
import threading
import time
import uuid
import zlib
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import update

from lamb.knowledge import access, embeddings, operations, worker
from lamb.knowledge.search import search
from lamb.library import operations as library_operations, settings
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ContentItem, KnowledgeSource
from tests.library.polling import wait_for_ready
from tests.library.test_library_pdf import lesson

DIMENSIONS = 512


def vector(text, dimensions=DIMENSIONS):
    """Texts with words in common are close, which is all these tests need."""
    found = [0.001] * dimensions
    for word in re.findall(r"\w+", text.lower()):
        found[zlib.crc32(word.encode()) % dimensions] += 1
    return found


class Provider(BaseHTTPRequestHandler):
    """Answers as OpenAI and as Ollama do."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        state = self.server.state
        state["requests"].append({"path": self.path, "key": self.headers.get("Authorization"), **body})
        if state["delay"]:
            time.sleep(state["delay"])
        status = state["status"].pop(0) if state["status"] else 200
        if state["refuse"] and any(state["refuse"] in text for text in body["input"]):
            status = 400
        rows = [vector(text, state["dimensions"]) for text in body["input"]]
        answer = {"embeddings": rows} if self.path == "/api/embed" else {
            "data": [{"index": index, "embedding": row} for index, row in reversed(list(enumerate(rows)))]}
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
    server.state = {"requests": [], "status": [], "dimensions": DIMENSIONS, "delay": 0, "refuse": None}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    server.state["organization"] = {"config": {"setups": {"default": {"providers": {
        "openai": {"api_key": "synthetic-key", "base_url": address + "/v1"},
        "ollama": {"base_url": address}}}}}}
    monkeypatch.setattr(embeddings, "organization_of", lambda organization: server.state["organization"])
    server.state["readable"] = lambda kb, libraries: set(libraries)
    monkeypatch.setattr(access, "readable", lambda kb, libraries: server.state["readable"](kb, libraries))
    monkeypatch.setattr(worker, "RETRY_SECONDS", (0, 0))
    monkeypatch.setattr(worker, "POLL_SECONDS", 0.05)
    yield server.state
    server.shutdown()
    server.server_close()


@pytest_asyncio.fixture
async def queue(client, provider):
    await worker.start()
    yield client
    await worker.stop()


def new_base(provider, **choice):
    profile = embeddings.choose(provider["organization"]) | choice
    kb = str(uuid.uuid4())
    operations.create(kb, "org-test", operations.settings_for(profile, 400))
    return kb


async def document(client, library, name, text):
    response = await client.post(f"/libraries/{library['id']}/import/file", files={"file": (name, text.encode())},
                                 data={"plugin_name": "simple_import", "title": name})
    assert response.status_code == 202, response.text
    return response.json()["item_id"]


async def settled(kb, build="documents", seconds=20):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        found = operations.get(kb)
        rows = found["documents"] if build == "documents" else (found["rebuild"] or {}).get("documents", [])
        if all(row["status"] in ("ready", "failed") for row in rows):
            return {row["title"]: row for row in rows}
        await asyncio.sleep(0.05)
    pytest.fail(f"Not prepared: {operations.get(kb)}")


RIVERS = "# Rivers\n\nThe glacier feeds the river in spring.\n\n## Mills\n\nA waterwheel turns the millstone.\n"
BIRDS = "# Birds\n\nThe swallow returns from Africa in March.\n"


@pytest.mark.asyncio
async def test_import_and_ask(queue, library, provider):
    kb = new_base(provider)
    # Added while the import still runs: it waits for the Library.
    items = [await document(queue, library, "rivers.md", RIVERS), await document(queue, library, "birds.md", BIRDS)]
    operations.add(kb, items)
    assert {row["status"] for row in (await settled(kb)).values()} == {"ready"}
    assert operations.counts([kb]) == {kb: 2}

    found = await search([kb], "swallow Africa March", 1)
    assert not found.problems
    (hit,) = found.hits
    assert (hit.item_id, hit.title, hit.library_id) == (items[1], "birds.md", library["id"])
    assert "Africa" in hit.text and hit.permalink.endswith(f"{items[1]}/content/full.md")
    assert operations.passages(kb, items[1])["passages"][0]["text"] == hit.text

    requests = len(provider["requests"])
    operations.add(kb, items)  # Already there: nothing is prepared or paid again.
    await asyncio.sleep(0.3)
    assert len(provider["requests"]) == requests
    assert {request["key"] for request in provider["requests"]} == {"Bearer synthetic-key"}


@pytest.mark.asyncio
async def test_examples_that_differ_only_in_their_indentation_are_both_found(queue, library, provider):
    always, sometimes = "if ready:\n    save()\nnotify()", "if ready:\n    save()\n    notify()"
    # A fenced block of 396 bytes fills a passage of 400, so each example has its own.
    blocks = [f"```python\n{code}\n# {'x' * (381 - len(code))}\n```" for code in (always, sometimes)]
    kb, other = new_base(provider), new_base(provider)
    item = await document(queue, library, "code.md", "\n\n".join(blocks))
    for base in (kb, other):
        operations.add(base, [item])
        await settled(base)
    texts = [hit.text for hit in (await search([kb, other], "ready save notify", 5)).hits]
    # Both of them, and each one once although two Knowledge Bases have it.
    assert len(texts) == 2 and sum(always in text for text in texts) == sum(sometimes in text for text in texts) == 1


@pytest.mark.asyncio
async def test_the_same_words_in_two_chapters_are_two_passages(queue, library, provider):
    rule = "Wear boots near the water. " + "Mud is deep here. " * 12
    text = f"# Rivers\n\n{rule}\n\n# Lakes\n\n{rule}\n"
    kb, other = new_base(provider), new_base(provider)
    item = await document(queue, library, "rules.md", text)
    for base in (kb, other):
        operations.add(base, [item])
        await settled(base)
    hits = (await search([kb, other], "boots near water", 5)).hits
    assert sorted(hit.headings[0] for hit in hits) == ["Lakes", "Rivers"], "Each place once, although two Knowledge Bases have it"


@pytest.mark.asyncio
async def test_removing_a_document_removes_its_passages(queue, library, provider):
    kb, other = new_base(provider), new_base(provider)
    rivers, birds = [await document(queue, library, name, text) for name, text in (("r.md", RIVERS), ("b.md", BIRDS))]
    for base in (kb, other):
        operations.add(base, [rivers, birds])
        await settled(base)
    assert operations.used_by(library["id"], rivers) == operations.used_by(library["id"]) == sorted([kb, other])

    assert operations.remove(kb, birds)
    assert "Africa" not in " ".join(hit.text for hit in (await search([kb], "swallow Africa", 5)).hits)
    assert "Africa" in (await search([other], "swallow Africa", 1)).hits[0].text
    # Deleting it from the Library reaches every Knowledge Base at once.
    library_operations.delete_item(library["id"], birds)
    assert "Africa" not in " ".join(hit.text for hit in (await search([other], "swallow Africa", 5)).hits)
    assert operations.delete_base(kb)
    assert kb in (await search([kb], "glacier", 1)).problems


@pytest.mark.asyncio
async def test_a_library_that_is_no_longer_shared_stops_answering(queue, library, provider):
    kb = new_base(provider)
    operations.add(kb, [await document(queue, library, "rivers.md", RIVERS)])
    await settled(kb)
    provider["readable"] = lambda kb, libraries: set()
    found = await search([kb], "glacier", 3)
    assert (found.hits, found.problems) == ([], {})
    # Nor is its text sent to a provider again.
    requests = len(provider["requests"])
    operations.rebuild(kb, operations.settings_for(embeddings.choose(provider["organization"])))
    assert [row["problem"] for row in (await settled(kb, "rebuild")).values()] == ["no_access"]
    assert len(provider["requests"]) == requests


@pytest.mark.asyncio
async def test_a_rebuild_replaces_the_passages_only_when_complete(queue, library, provider):
    kb = new_base(provider)
    items = [await document(queue, library, "rivers.md", RIVERS), await document(queue, library, "birds.md", BIRDS)]
    operations.add(kb, items)
    await settled(kb)
    ollama = operations.settings_for({"provider": "ollama", "model": "nomic-embed-text"}, 300)

    provider["status"] = [400]
    provider["dimensions"] = 64
    operations.rebuild(kb, ollama)
    states = sorted(row["status"] for row in (await settled(kb, "rebuild")).values())
    assert states == ["failed", "ready"]
    provider["dimensions"] = DIMENSIONS
    assert "Africa" in (await search([kb], "swallow Africa", 1)).hits[0].text  # The first set still answers.
    with pytest.raises(HTTPException) as refused:
        operations.rebuild(kb, ollama)
    assert refused.value.status_code == 409

    provider["dimensions"] = 64
    operations.add(kb, items)  # Tries the failed one again.
    limit = time.monotonic() + 10
    while operations.get(kb)["rebuild"] and time.monotonic() < limit:
        await asyncio.sleep(0.05)
    assert operations.get(kb)["settings"] == ollama
    assert "Africa" in (await search([kb], "swallow Africa", 1)).hits[0].text
    assert provider["requests"][-1]["path"] == "/api/embed" and provider["requests"][-1]["truncate"] is False


@pytest.mark.asyncio
async def test_a_late_result_does_not_touch_another_document(client, library, provider, _library_store):
    """SQLite gives the number of a removed document to the next one."""
    kb = new_base(provider)
    items = [await document(client, library, "rivers.md", RIVERS), await document(client, library, "birds.md", BIRDS)]
    with get_session_direct() as db:
        db.execute(update(ContentItem).where(ContentItem.id.in_(items)).values(status="ready"))
        db.commit()
    first, second = items
    for item in (second, first):  # The same document again is another job too.
        operations.add(kb, [first])
        late = worker._claim()
        operations.remove(kb, first)
        operations.add(kb, [item])
        current = worker._claim()
        assert late["source"] == current["source"]
        found = worker.chunking.split([(None, RIVERS)], 400)
        vectors = np.array([vector(passage.text) for passage in found], dtype=np.float32)
        worker._store(late, found, vectors)
        worker._fail(late, "key_refused")
        (row,) = operations.get(kb)["documents"]
        assert (row["item_id"], row["status"], row["problem"], row["passage_count"]) == (item, "processing", None, 0)
        worker._store(current, found, vectors)
        assert operations.get(kb)["documents"][0]["status"] == "ready"
        operations.remove(kb, item)


@pytest.mark.asyncio
@pytest.mark.parametrize("whole", (False, True))
async def test_deleting_from_the_library_can_complete_a_rebuild(queue, library, provider, whole):
    other = library_operations.create_library(str(uuid.uuid4()), "org-test", f"Other {uuid.uuid4()}")
    kb = new_base(provider)
    kept = await document(queue, library, "rivers.md", RIVERS)
    gone = await document(queue, other, "birds.md", BIRDS)
    operations.add(kb, [kept, gone])
    await settled(kb)
    provider["dimensions"] = 64
    provider["refuse"] = "swallow"
    wanted = operations.settings_for({"provider": "ollama", "model": "nomic-embed-text"}, 300)
    operations.rebuild(kb, wanted)
    assert sorted(row["status"] for row in (await settled(kb, "rebuild")).values()) == ["failed", "ready"]
    library_operations.delete_library(other["id"]) if whole else library_operations.delete_item(other["id"], gone)
    found = operations.get(kb)
    assert found["rebuild"] is None and found["settings"] == wanted
    assert [row["item_id"] for row in found["documents"]] == [kept]
    provider["refuse"] = None
    assert [hit.item_id for hit in (await search([kb], "swallow Africa", 5)).hits] == [kept]


@pytest.mark.asyncio
async def test_a_failed_document_says_why(queue, library, provider):
    kb = new_base(provider)
    provider["status"] = [503, 429]
    operations.add(kb, [await document(queue, library, "rivers.md", RIVERS)])
    assert (await settled(kb))["rivers.md"]["status"] == "ready"  # Two outages are not a failure.

    provider["status"] = [401]
    operations.add(kb, [await document(queue, library, "birds.md", BIRDS)])
    assert (await settled(kb))["birds.md"]["problem"] == "key_refused"
    provider["organization"] = {"config": {}}
    operations.add(kb, [await document(queue, library, "third.md", "# Third\n\nText.")])
    assert (await settled(kb))["third.md"]["problem"] == "not_configured"
    assert (await search([kb], "glacier", 1)).problems[kb].problem == "not_configured"


@pytest.mark.asyncio
async def test_a_changed_model_is_not_mixed_with_the_old_vectors(queue, library, provider):
    kb = new_base(provider)
    operations.add(kb, [await document(queue, library, "rivers.md", RIVERS)])
    await settled(kb)
    provider["dimensions"] = 128
    found = await search([kb], "glacier", 1)
    assert not found.hits and found.problems[kb].problem == "model_changed"


@pytest.mark.asyncio
async def test_a_silent_provider_does_not_stop_lamb(queue, library, provider, monkeypatch):
    kb = new_base(provider)
    operations.add(kb, [await document(queue, library, "rivers.md", RIVERS)])
    await settled(kb)
    monkeypatch.setattr("lamb.knowledge.search.QUESTION_SECONDS", 0.5)
    provider["delay"] = 3
    beats = 0

    async def beat():
        nonlocal beats
        while True:
            await asyncio.sleep(0.02)
            beats += 1

    other = asyncio.create_task(beat())
    started = time.monotonic()
    found = await search([kb], "glacier", 1)
    other.cancel()
    assert found.problems[kb].problem == "unavailable"
    assert time.monotonic() - started < 2 and beats > 10


@pytest.mark.asyncio
async def test_a_restart_prepares_again_what_was_not_stored(client, library, provider):
    kb = new_base(provider)
    item = await document(client, library, "rivers.md", RIVERS)
    operations.add(kb, [item])
    provider["delay"] = 30
    await worker.start()
    limit = time.monotonic() + 15
    while not provider["requests"] and time.monotonic() < limit:
        await asyncio.sleep(0.05)
    started = time.monotonic()
    await worker.stop()
    assert time.monotonic() - started < 5
    assert operations.get(kb)["documents"][0]["status"] == "processing"
    provider["delay"] = 0
    await worker.start()
    try:
        assert (await settled(kb))["rivers.md"]["status"] == "ready"
    finally:
        await worker.stop()


def test_documents_of_another_organization_are_not_found(provider, _library_store):
    kb = new_base(provider)
    library_id = f"other-{uuid.uuid4().hex[:6]}"
    library_operations.create_library(library_id, "org-other", library_id)
    from io import BytesIO
    item = library_operations.import_file(library_id, BytesIO(b"secret"), "a.txt", "text/plain", "simple_import", "a")
    with pytest.raises(HTTPException) as refused:
        operations.add(kb, [item["item_id"]])
    assert refused.value.status_code == 404
    library_operations.delete_library(library_id)


@pytest.mark.parametrize("answer", [[], [[1, 2]], [[0, 0], [1, 1]], [[1, float("nan")], [1, 1]], [[1], [1, 2]], "text"])
def test_unusable_vectors_are_refused(answer):
    with pytest.raises(embeddings.EmbeddingError):
        embeddings._matrix(answer, 2)
    assert np.allclose(np.linalg.norm(embeddings._matrix([[3, 4], [1, 0]], 2), axis=1), 1)


def test_the_organization_chooses_the_model():
    def setup(**setups):
        return {"config": {"setups": {"default": setups}}}

    both = {"openai": {"api_key": "k"}, "ollama": {"base_url": "http://o"}}
    assert embeddings.choose(setup(providers=both))["model"] == "text-embedding-3-small"
    assert embeddings.choose(setup(providers=both, embeddings={"provider": "ollama"})) == {
        "provider": "ollama", "model": "nomic-embed-text",
        "document_prefix": "search_document: ", "query_prefix": "search_query: "}
    for providers in ({}, {"openai": {"api_key": ""}}, {"openai": {"api_key": "k", "enabled": False}}):
        with pytest.raises(embeddings.EmbeddingError):
            embeddings.choose(setup(providers=providers))


async def updated(kb, seconds=20):
    """Wait until no corrected document is being prepared again."""
    limit = time.monotonic() + seconds
    while any(row["update"] == "running" for row in operations.get(kb)["documents"]):
        assert time.monotonic() < limit, operations.get(kb)
        await asyncio.sleep(0.05)
    return {row["item_id"]: row for row in operations.get(kb)["documents"]}


async def illustrated(client, library):
    """Page three shows a filter, whose caption is the description. Page four shows it again, and a pump."""
    response = await client.post(
        f"/libraries/{library['id']}/import/file", data={"plugin_name": "markitdown_import", "title": "Guide"},
        files={"file": ("guide.pdf", lesson().tobytes(), "application/pdf")})
    item = response.json()["item_id"]
    assert await wait_for_ready(client, library["id"], item) == "ready"
    return item


@pytest.mark.asyncio
async def test_a_corrected_figure_reaches_the_knowledge_base(queue, library, provider):
    item, kb = await illustrated(queue, library), new_base(provider)
    lib = library["id"]
    operations.add(kb, [item], lib)
    await settled(kb)
    figures = {row["name"]: row for row in library_operations.list_figures(lib, item)["figures"]}
    (sand,), (pump,) = ([row for row in figures.values() if word in row["description"]] for word in ("sand", "pump"))
    assert (sand["page"], pump["page"], sand["corrected"], sand["original"]) == (3, 4, False, sand["description"])

    def words():
        return "\n".join(row["text"] for row in operations.passages(kb, item)["passages"])

    before = words()
    library_operations.correct_item(lib, item, figures={sand["name"]: "Three layers:\n[gravel], sand and charcoal", pump["name"]: ""})
    assert operations.get(kb)["documents"][0]["status"] == "ready", "It keeps answering while it is updated"
    done = (await updated(kb))[item]
    assert (done["status"], done["update"], done["problem"]) == ("ready", None, None)
    assert "![Three layers: (gravel), sand and charcoal](../images/" in words() and f"![](../images/{pump['name']})" in words()
    assert (await search([kb], "charcoal", 1)).hits[0].first_page in (3, 4)

    # The rest of the document, the original and the converted file do not change.
    markdown = library_operations.read(lib, item, "content/full.md").body.decode()
    assert "charcoal" in markdown and "Compare both stations." in markdown
    organization = library_operations.get_library(lib)["organization_id"]
    converted = settings.CONTENT_DIR / organization / lib / item / "content" / "full.md"
    assert "charcoal" not in converted.read_text()
    again = {row["name"]: row for row in library_operations.list_figures(lib, item)["figures"]}
    assert again[pump["name"]] == {**pump, "description": "", "corrected": True} and again.keys() == figures.keys()

    library_operations.correct_item(lib, item, figures={sand["name"]: None, pump["name"]: None})
    await updated(kb)
    assert words() == before
    assert {row["name"]: row for row in library_operations.list_figures(lib, item)["figures"]} == figures


@pytest.mark.asyncio
async def test_corrections_travel_with_an_exported_library(client, library):
    lib, item = library["id"], await illustrated(client, library)
    name = library_operations.list_figures(lib, item)["figures"][0]["name"]
    library_operations.correct_item(lib, item, title="  River   guide ", figures={name: "Layers of sand"})
    copy = library_operations.import_library("org-copy", library_operations.export_library(lib), "copy.zip")["library_id"]
    (row,) = library_operations.list_items(copy)["items"]
    assert row["title"] == "River guide"
    assert library_operations.list_figures(copy, row["id"])["figures"][0]["description"] == "Layers of sand"
    assert library_operations.read(lib, item, "metadata")["title"] == "River guide"
    assert library_operations.get_item(lib, item)["metadata"]["title"] == "River guide"


@pytest.mark.parametrize("wrong,status", [
    ({}, 422), ({"title": " "}, 422), ({"title": "x" * 501}, 422), ({"figures": {"img_099.png": "x"}}, 404),
    ({"figures": {"../../metadata.json": "x"}}, 404), ({"figures": {"img_001.png": "x" * 1001}}, 422)])
@pytest.mark.asyncio
async def test_an_impossible_correction_changes_nothing(client, library, wrong, status):
    lib = library["id"]
    item = await document(client, library, "rivers.md", RIVERS)
    assert await wait_for_ready(client, lib, item) == "ready"
    with pytest.raises(HTTPException) as refused:
        library_operations.correct_item(lib, item, **wrong)
    assert refused.value.status_code == status
    assert library_operations.get_item(lib, item)["title"] == "rivers.md"


@pytest.mark.asyncio
async def test_a_failed_update_keeps_the_earlier_passages(queue, library, provider):
    item, kb = await document(queue, library, "rivers.md", RIVERS), new_base(provider)
    operations.add(kb, [item], library["id"])
    await settled(kb)
    provider["status"] = [500] * 3
    library_operations.correct_item(library["id"], item, title="Rivers of the Pyrenees")
    row = (await updated(kb))[item]
    assert (row["status"], row["update"], row["problem"]) == ("ready", "failed", "unavailable")
    provider["status"] = []
    (hit,) = (await search([kb], "millstone", 1)).hits
    assert "millstone" in hit.text and hit.title == "Rivers of the Pyrenees"

    sent = len(provider["requests"])
    operations.add(kb, [item], library["id"])  # Try again.
    assert (await updated(kb))[item]["update"] is None
    assert provider["requests"][sent]["input"][0].startswith("Rivers of the Pyrenees")


@pytest.mark.parametrize("end", ["works", "fails", "restart", "never"])
@pytest.mark.asyncio
async def test_the_last_attempt_of_an_update_fails_only_when_it_ends(client, library, provider, end):
    item, kb = await document(client, library, "rivers.md", RIVERS), new_base(provider)
    assert await wait_for_ready(client, library["id"], item) == "ready"
    operations.add(kb, [item], library["id"])
    await worker._prepare(worker._claim())
    library_operations.correct_item(library["id"], item, title="Rivers of the Pyrenees")

    def store(**values):
        with get_session_direct() as db:
            db.execute(update(KnowledgeSource).values(**values))
            db.commit()

    def state():
        (row,) = operations.get(kb)["documents"]
        return row["status"], row["update"], row["problem"]

    store(attempts=operations.MAX_ATTEMPTS - 1)
    last = worker._claim()
    assert last["attempts"] == operations.MAX_ATTEMPTS and state() == ("ready", "running", None)
    if end == "works":
        await worker._prepare(last)
        assert state() == ("ready", None, None)
        return
    if end == "fails":
        provider["status"] = [500]
        await worker._prepare(last)
    elif end == "restart":
        worker.recover()
    else:
        store(next_attempt=datetime.now(UTC) - timedelta(seconds=1))
    assert state() == ("ready", "failed", {"fails": "unavailable", "restart": "other", "never": None}[end])
    assert worker._claim() is None and (await search([kb], "millstone", 1)).hits
    operations.add(kb, [item], library["id"])  # Try again.
    assert state()[1] == "running"
    await worker._prepare(worker._claim())
    assert state() == ("ready", None, None)


@pytest.mark.asyncio
async def test_a_correction_during_the_preparation_is_not_lost(client, library, provider):
    """The worker already read the document when the teacher corrects it."""
    item, kb = await document(client, library, "rivers.md", RIVERS), new_base(provider)
    assert await wait_for_ready(client, library["id"], item) == "ready"
    operations.add(kb, [item], library["id"])
    first = worker._claim()
    library_operations.correct_item(library["id"], item, title="First correction")
    await worker._prepare(first)
    assert operations.get(kb)["documents"][0]["update"] == "running"
    second = worker._claim()
    assert second["title"] == "First correction" and worker._claim() is None, "One at a time"
    library_operations.correct_item(library["id"], item, title="Second correction")
    third = worker._claim()
    await worker._prepare(second)  # Too late: the third one has replaced it.
    assert operations.get(kb)["documents"][0]["update"] == "running"
    await worker._prepare(third)
    (row,) = operations.get(kb)["documents"]
    assert (row["update"], row["title"], worker._claim()) == (None, "Second correction", None)


@pytest.mark.asyncio
async def test_a_document_left_without_words_stops_answering(client, library, provider):
    item, kb = await document(client, library, "rivers.md", RIVERS), new_base(provider)
    assert await wait_for_ready(client, library["id"], item) == "ready"
    operations.add(kb, [item], library["id"])
    await worker._prepare(worker._claim())
    library_operations.correct_item(library["id"], item, title="Empty")
    job = worker._claim()
    worker._fail(job, "no_text")
    (row,) = operations.get(kb)["documents"]
    assert (row["status"], row["problem"], row["update"], row["passage_count"]) == ("failed", "no_text", None, 0)
    assert not (await search([kb], "millstone", 1)).hits
    operations.add(kb, [item], library["id"])
    await worker._prepare(worker._claim())
    assert operations.get(kb)["documents"][0]["status"] == "ready"


@pytest.mark.parametrize("prepared", [False, True])
@pytest.mark.asyncio
async def test_a_failure_does_not_use_up_the_attempts_of_a_newer_correction(client, library, provider, prepared):
    lib = library["id"]
    item, kb = await document(client, library, "rivers.md", RIVERS), new_base(provider)
    assert await wait_for_ready(client, lib, item) == "ready"
    operations.add(kb, [item], lib)
    if prepared:
        await worker._prepare(worker._claim())
        library_operations.correct_item(lib, item, title="First correction")
    first = worker._claim()
    library_operations.correct_item(lib, item, title="Second correction")
    provider["status"] = [401]
    await worker._prepare(first)
    (row,) = operations.get(kb)["documents"]
    assert (row["status"], row["update"], row["problem"]) == (("ready", "running", None) if prepared else ("pending", None, None))
    await worker._prepare(worker._claim())
    (row,) = operations.get(kb)["documents"]
    assert (row["status"], row["update"]) == ("ready", None)
    assert provider["requests"][-1]["input"][0].startswith("Second correction")
