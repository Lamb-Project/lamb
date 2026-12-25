"""Who may do what with a Knowledge Base inside LAMB, and what its assistant receives."""
import asyncio
import re
import zlib
from uuid import uuid4

import pytest

from lamb.knowledge import embeddings, operations, worker
from lamb.lamb_classes import Assistant
from lamb.library import operations as library_operations
from lamb.library import settings
from lamb.library.database.connection import get_session_direct, init_db
from lamb.library.database.models import ContentItem
from tests.test_admin_keys import place  # noqa: F401

PROVIDERS = {"setups": {"default": {"providers": {"openai": {"api_key": "synthetic", "base_url": "http://model.invalid"}}}}}


def vectors(texts):
    rows = []
    for text in texts:
        row = [0.001] * 256
        for word in re.findall(r"\w+", text.lower()):
            row[zlib.crc32(word.encode()) % 256] += 1
        rows.append(row)
    return rows


@pytest.fixture
def school(place, monkeypatch):  # noqa: F811
    from creator_interface import knowledges_router as legacy

    monkeypatch.setattr(settings, "ENABLED", True)
    settings.ensure_directories()
    init_db()
    place["db"].update_organization_config(place["orgs"]["home"], PROVIDERS)
    asked = []

    async def model(client, provider, config, name, texts):
        assert config["api_key"] == "synthetic"
        asked.append(texts)
        if place.get("down"):
            raise embeddings.EmbeddingError("unavailable", retry=True, status=503)
        return vectors(texts)

    async def offline(*args, **kwargs):
        return False

    monkeypatch.setattr(embeddings, "_request", model)
    monkeypatch.setattr(legacy.kb_server_manager, "is_kb_server_available", offline)
    place["asked"], place["down"] = asked, False
    return place


def call(place, who, method, route, **body):  # noqa: F811
    return place["client"].request(method, "/creator/knowledgebases" + route, headers=place["people"][who][1],
                                   **({"json": body} if body else {}))


def library(place, who, *texts, shared=False):  # noqa: F811
    """A Library with documents already imported."""
    user = place["people"][who][0]
    org = place["orgs"]["home" if who != "stranger" else "other"]
    lib = str(uuid4())
    assert place["db"].create_library(lib, f"Library {lib[:8]}", user["id"], org)
    place["db"].toggle_library_sharing(lib, shared)
    library_operations.create_library(lib, str(org), lib)
    items = []
    for text in texts:
        item = str(uuid4())
        folder = settings.CONTENT_DIR / str(org) / lib / item / "content"
        folder.mkdir(parents=True)
        (folder / "full.md").write_text(text)
        with get_session_direct() as db:
            db.add(ContentItem(id=item, library_id=lib, organization_id=str(org), title=text.split("\n")[0][2:],
                               source_type="file", base_path="x", permalink_base=f"/docs/{org}/{lib}/{item}",
                               import_plugin="simple_import", status="ready"))
            db.commit()
        items.append(item)
    return lib, items


def prepare():
    while (job := worker._claim()) is not None:
        asyncio.run(worker._prepare(job))


def base(place, who="member"):  # noqa: F811
    made = call(place, who, "POST", "", name="Rivers", description="Unit 1", engine="lamb")
    assert made.status_code == 200, made.text
    return made.json()["kb_id"]


MILLS = "# Mills\n\nThe waterwheel turns the millstone. ![A wheel](/docs/1/2/3/content/images/img_001.png)"
BIRDS = "# Birds\n\nThe swallow returns from Africa in March."


def test_a_teacher_builds_and_asks(school):
    kb = base(school)
    lib, items = library(school, "member", MILLS, BIRDS)
    added = call(school, "member", "POST", f"/kb/{kb}/documents", library_id=lib, item_ids=items)
    assert added.status_code == 202 and {row["status"] for row in added.json()["documents"]} == {"pending"}
    prepare()
    found = call(school, "member", "GET", f"/kb/{kb}").json()
    assert (found["name"], found["description"], found["legacy"], found["is_owner"]) == ("Rivers", "Unit 1", False, True)
    assert {row["status"] for row in found["documents"]} == {"ready"}
    # The old KB Server does not answer here. LAMB's own are listed anyway.
    (row,) = [kb_ for kb_ in call(school, "member", "GET", "/user").json()["knowledge_bases"] if kb_["id"] == kb]
    assert (row["document_count"], row["legacy"]) == (2, False)

    answer = call(school, "member", "POST", f"/kb/{kb}/query", query_text="swallow Africa",
                  plugin_params={"top_k": 1}).json()
    (hit,) = answer["results"]
    assert "Africa" in hit["data"] and hit["metadata"]["item_id"] == items[1]
    passages = call(school, "member", "GET", f"/kb/{kb}/documents/{items[1]}/passages").json()
    assert passages["total"] == 1

    assert call(school, "member", "PATCH", f"/kb/{kb}", description="Unit 2").status_code == 200
    assert call(school, "member", "GET", f"/kb/{kb}").json()["description"] == "Unit 2"
    assert call(school, "member", "POST", f"/kb/{kb}/rebuild", passage_bytes=300).status_code == 202
    assert call(school, "member", "DELETE", f"/kb/{kb}/rebuild").status_code == 200
    assert call(school, "member", "DELETE", f"/kb/{kb}/documents/{items[0]}").status_code == 200
    assert call(school, "member", "DELETE", f"/kb/{kb}").status_code == 200
    assert call(school, "member", "GET", f"/kb/{kb}").status_code == 404
    assert library_operations.get_item(lib, items[0])["status"] == "ready"


def test_only_its_owner_changes_it(school):
    kb = base(school)
    lib, items = library(school, "member", MILLS)
    writes = [("POST", f"/kb/{kb}/documents", {"library_id": lib, "item_ids": items}),
              ("DELETE", f"/kb/{kb}/documents/{items[0]}", {}), ("POST", f"/kb/{kb}/rebuild", {"passage_bytes": 500}),
              ("DELETE", f"/kb/{kb}/rebuild", {}), ("PATCH", f"/kb/{kb}", {"name": "Mine"}), ("DELETE", f"/kb/{kb}", {}),
              ("GET", f"/kb/{kb}/documents/{items[0]}/passages", {})]
    for who in ("stranger", "orgadmin"):
        assert call(school, who, "GET", f"/kb/{kb}").status_code == 404
        assert call(school, who, "POST", f"/kb/{kb}/query", query_text="mill").status_code == 404
        for method, route, body in writes:
            assert call(school, who, method, route, **body).status_code == 404
    assert call(school, "member", "PUT", f"/kb/{kb}/share", is_shared=True).status_code == 200
    assert call(school, "orgadmin", "GET", f"/kb/{kb}").json()["can_modify"] is False
    assert kb in [row["id"] for row in call(school, "orgadmin", "GET", "/shared").json()["knowledge_bases"]]
    for method, route, body in writes:
        assert call(school, "orgadmin", method, route, **body).status_code == 403
    assert call(school, "stranger", "GET", f"/kb/{kb}").status_code == 404


def test_it_answers_only_from_libraries_its_owner_can_open(school):
    kb = base(school)
    private, hidden = library(school, "orgadmin", BIRDS)
    assert call(school, "member", "POST", f"/kb/{kb}/documents", library_id=private, item_ids=hidden).status_code == 404
    mine, _ = library(school, "member", MILLS)
    # The document of another Library, named with one's own.
    assert call(school, "member", "POST", f"/kb/{kb}/documents", library_id=mine, item_ids=hidden).status_code == 404

    school["db"].toggle_library_sharing(private, True)
    assert call(school, "member", "POST", f"/kb/{kb}/documents", library_id=private, item_ids=hidden).status_code == 202
    prepare()
    question = {"query_text": "swallow", "plugin_params": {"top_k": 3}}
    assert call(school, "member", "POST", f"/kb/{kb}/query", **question).json()["results"]
    school["db"].toggle_library_sharing(private, False)
    assert call(school, "member", "POST", f"/kb/{kb}/query", **question).json()["results"] == []
    assert call(school, "member", "GET", f"/kb/{kb}").json()["documents"][0]["status"] == "withdrawn"


def test_without_a_provider_or_a_library(school, monkeypatch):
    school["db"].update_organization_config(school["orgs"]["home"], {"setups": {"default": {"providers": {}}}})
    refused = call(school, "member", "POST", "", name="Rivers", engine="lamb")
    assert refused.status_code == 409 and "administrator" in refused.json()["detail"]
    monkeypatch.setattr(settings, "ENABLED", False)
    school["db"].update_organization_config(school["orgs"]["home"], PROVIDERS)
    assert call(school, "member", "POST", "", name="Rivers", engine="lamb").status_code == 503


def test_what_the_assistant_receives(school):
    from lamb.completions.rag import context_aware_rag

    kb = base(school)
    lib, items = library(school, "member", MILLS, BIRDS)
    call(school, "member", "POST", f"/kb/{kb}/documents", library_id=lib, item_ids=items)
    prepare()
    owner = school["people"]["member"][0]
    tutor = Assistant(name="t", organization_id=school["orgs"]["home"], owner=owner["email"], api_callback="{}",
                      description="", system_prompt="", prompt_template="{context}{user_input}",
                      pre_retrieval_endpoint="", post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=1,
                      RAG_collections=kb)

    def ask(*turns):
        return asyncio.run(context_aware_rag.rag_processor([{"role": role, "content": text} for role, text in turns], tutor))

    school["asked"].clear()
    found = ask(("user", "waterwheel millstone"))
    assert school["asked"] == [["waterwheel millstone"]]  # As written, and once.
    assert found["context"] == "[Source: Mills]\n# Mills\n\nThe waterwheel turns the millstone. [Figure: A wheel]"
    assert found["sources"][0]["title"] == "Mills" and "url" not in found["sources"][0]
    assert "Africa" in ask(("user", "waterwheel"), ("assistant", "Yes."), ("user", "swallow Africa"))["context"]

    school["down"] = True
    failed = ask(("user", "waterwheel"))
    assert failed["error"] and failed["sources"] == [] and "could not be searched" in failed["context"]


def test_an_assistant_uses_one_kind_of_knowledge_base(school):
    from lamb.services.rag_collections import engine_errors

    kb, old = base(school), str(10_000_000 + uuid4().int % 1_000_000)
    member = school["people"]["member"][0]
    assert school["db"].register_kb(old, "Old", member["id"], school["orgs"]["home"])
    assert engine_errors(kb, "context_aware_rag") == [] == engine_errors(old, "simple_rag") == engine_errors("", "no_rag")
    assert engine_errors(kb, "simple_rag") and engine_errors(f"{old},{kb}", "context_aware_rag")
    # Nothing new can be written to an old one through these routes.
    lib, items = library(school, "member", MILLS)
    assert call(school, "member", "POST", f"/kb/{old}/documents", library_id=lib, item_ids=items).status_code == 409
    operations.delete_base(kb)
