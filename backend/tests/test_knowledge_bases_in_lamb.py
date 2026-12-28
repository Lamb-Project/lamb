"""Who may do what with a Knowledge Base inside LAMB, and what its assistant receives."""
import asyncio
import json
import re
import zlib
from uuid import uuid4

import pytest

from lamb.knowledge import embeddings, operations, worker
from lamb.lamb_classes import Assistant
from lamb.library import operations as library_operations
from lamb.library import plugins, settings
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
    from creator_interface import legacy_knowledge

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

    async def offline(user):
        return {}, False

    monkeypatch.setattr(embeddings, "_request", model)
    monkeypatch.setattr(legacy_knowledge, "owned", offline)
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
    made = call(place, who, "POST", "", name="Rivers", description="Unit 1")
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


def test_an_uploaded_course_document_is_cited_with_its_moodle_page(school):
    plugins.discover()
    page = "https://moodle.test/mod/page/view.php?id=22"
    lib, _ = library(school, "member")
    headers = school["people"]["member"][1]

    def upload(source):
        return school["client"].post(f"/creator/libraries/{lib}/upload", headers=headers,
                                     files={"file": ("birds.md", BIRDS.encode(), "text/markdown")},
                                     data={"plugin_name": "simple_import", "title": "Unit 1/Birds", "source_url": source})
    for wrong in ("javascript:alert(1)", "https://moodle.test/a b", "https://m.test/" + "x" * 2100):
        assert upload(wrong).status_code == 422
    first = upload(page)
    assert first.status_code == 200, first.text
    item = first.json()["item_id"]
    assert upload(page).json() | {"status": ""} == first.json() | {"already_present": True, "status": ""}
    shown = library_operations.get_item(lib, item)
    assert (shown["title"], shown["source_type"], shown["source_url"]) == ("Unit 1/Birds", "file", page)
    # The converter is tested elsewhere. Its result is written here.
    with get_session_direct() as db:
        row = db.get(ContentItem, item)
        folder = settings.CONTENT_DIR / row.organization_id / lib / item / "content"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "full.md").write_text(BIRDS)
        row.status = "ready"
        db.commit()
    kb = base(school)
    assert call(school, "member", "POST", f"/kb/{kb}/documents", library_id=lib, item_ids=[item]).status_code == 202
    prepare()
    (hit,) = call(school, "member", "POST", f"/kb/{kb}/query", query_text="swallow").json()["results"]
    assert hit["metadata"]["source_url"] == page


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


def test_without_a_provider_or_storage(school, monkeypatch):
    school["db"].update_organization_config(school["orgs"]["home"], {"setups": {"default": {"providers": {}}}})
    refused = call(school, "member", "POST", "", name="Rivers")
    assert refused.status_code == 409 and "administrator" in refused.json()["detail"]
    monkeypatch.setattr("lamb.library.database.connection._SessionLocal", None)  # Its storage could not open.
    school["db"].update_organization_config(school["orgs"]["home"], PROVIDERS)
    assert call(school, "member", "POST", "", name="Rivers").status_code == 503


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
    assert engine_errors(kb, "simple_rag")
    # Nothing new can be written to an old one through these routes.
    lib, items = library(school, "member", MILLS)
    assert call(school, "member", "POST", f"/kb/{old}/documents", library_id=lib, item_ids=items).status_code == 409
    operations.delete_base(kb)


def legatus(place, who="member"):  # noqa: F811
    """LEGATUS's shell, signed in as somebody."""
    from lamb.aac.liteshell.shell import LiteShell

    user, headers = place["people"][who]

    class Creator:
        def __getattr__(self, method):
            async def send(path, **kwargs):
                answer = place["client"].request(method.upper(), path, headers=headers, **kwargs)
                if answer.status_code >= 400:
                    raise ValueError(f"API error ({answer.status_code}): {answer.text}")
                return answer.json()
            return send

    return LiteShell("unused", "token", user["email"], user["id"], _http_client=Creator())


def test_legatus_works_with_names(school):
    from lamb.aac.approvals import basic_values

    shell = legatus(school)
    lib, items = library(school, "member", MILLS, BIRDS)
    name = school["db"].get_library(lib)["name"]

    def run(command):
        result = asyncio.run(shell.execute("lamb " + command))
        assert result.success, result.error
        return result.data

    kb = run('kb create "River course"')["kb_id"]
    assert len(run(f'kb add "River course" "{name}" --all')["documents"]) == 2
    prepare()
    assert [row["status"] for row in run('kb documents "river course"')["documents"]] == ["ready", "ready"]
    assert run(f'library items "{name}" --status ready')["total"] == 2
    # Before a document is deleted, LEGATUS and the approval card say who loses it.
    gone = f"library delete-item {lib} {items[0]}"
    card = basic_values({"command": "lamb " + gone,
                         "names": asyncio.run(shell.resource_names("library.delete-item", [lib, items[0]]))}, "ca")
    assert "Bases de coneixement que en perden el contingut:** River course" in card and "Mills" in card
    assert "LAMB could not check it" in basic_values({"command": "lamb " + gone}, "en")
    assert run(f'library item "{name}" {items[0]}')["used_by"] == {
        "knowledge_bases": ["River course"], "others": 0, "assistants": [], "other_assistants": 0}
    assert run(f'library get "{name}"')["used_by"]["knowledge_bases"] == ["River course"]
    assert run(f"kb query {kb} swallow --top-k 1")["results"][0]["metadata"]["title"] == "Birds"

    command = f"lamb kb remove {kb} {items[0]}"
    names = asyncio.run(shell.resource_names("kb.remove", [kb, items[0]]))
    card = basic_values({"command": command, "names": names}, "ca")
    assert "Treure un document d’una base de coneixement" in card and "River course" in card and "Mills" in card
    assert kb not in card and items[0] not in card
    unread = basic_values({"command": command}, "en")
    assert items[0].replace("-", "") in unread.replace("\\", "").replace("-", "")

    for refused in (f"kb add {kb} {lib}", f"kb add {kb} {lib} --all false", f"kb add {kb} {lib} {items[0]} --all", f"library import-url {lib}",
                    f"library import-url {lib} --url file:///etc/passwd", f"kb rebuild {kb} --passage-bytes many"):
        assert not asyncio.run(shell.execute("lamb " + refused)).success


def test_correcting_a_document(school):
    """Its owner corrects it, by hand or with LEGATUS. A colleague who can read it cannot."""
    from lamb.aac.approvals import basic_values

    lib, (item,) = library(school, "member", "# Mills\n\nThe wheel turns. ![A wheel](images/img_001.png)", shared=True)
    folder = settings.CONTENT_DIR / str(school["orgs"]["home"]) / lib / item / "content" / "images"
    folder.mkdir()
    (folder / "img_001.png").write_bytes(b"synthetic")
    root = f"/creator/libraries/{lib}/items/{item}"

    def web(who, method, route, **body):
        return school["client"].request(method, route, headers=school["people"][who][1], **({"json": body} if body else {}))

    seen = web("colleague", "GET", root + "/figures")
    assert seen.json()["figures"] == [{"name": "img_001.png", "page": None, "description": "A wheel",
                                       "original": "A wheel", "corrected": False}]
    assert web("colleague", "PUT", root, title="Mine").status_code == 403
    assert web("stranger", "GET", root + "/figures").status_code in (403, 404)
    assert web("member", "PUT", root, title="Watermills").json()["title"] == "Watermills"
    described = root + "/figures/img_001.png/description"
    assert web("colleague", "POST", described).status_code == 403
    assert web("stranger", "POST", described).status_code in (403, 404)
    assert "no model that describes figures" in web("member", "POST", described).json()["detail"]

    shell = legatus(school)
    card = basic_values({"command": f"library describe-figure {lib} {item} img_001.png",
                         "names": {lib: "Mills", item: "Watermills", "figures go to": "eyes (openai)"}}, "en")
    for shown in ("Send a figure to a model", "Watermills", "img_001.png", "eyes (openai)"):
        assert shown in card.replace("\\", ""), card

    def run(command):
        return asyncio.run(shell.execute("lamb " + command))

    # The administrator changed the model after the teacher read the card.
    config = school["db"].get_organization_by_id(school["orgs"]["home"])["config"]
    changed = json.loads(json.dumps(config))
    changed["setups"]["default"].setdefault("library", {})["figure_descriptions"] = {"provider": "openai", "model": "other"}
    school["db"].update_organization(school["orgs"]["home"], config=changed)
    shell.approved = {"figures go to": "eyes (openai)"}
    refused = run(f"library describe-figure {lib} {item} img_001.png")
    assert not refused.success and "another model" in refused.error
    assert web("member", "POST", described, provider="openai", model="eyes").status_code == 409
    assert asyncio.run(shell.resource_names("library.describe-figure", [lib, item, "img_001.png"]))["figures go to"] == "other (openai)"
    school["db"].update_organization(school["orgs"]["home"], config=config)
    shell.approved = None

    command = f'library update-item {lib} {item} --figure img_001.png --description ""'
    names = asyncio.run(shell.resource_names("library.update-item", [lib, item], {"figure": "img_001.png"}))
    card = basic_values({"command": "lamb " + command, "names": names}, "ca")
    for expected in ("Corregir un document", "Watermills", "Descripció fins ara:** A wheel", "Cap, així que els assistents"):
        assert expected in card, card
    assert run(command).data["title"] == "Watermills"
    assert run(f"library figures {lib} {item}").data["figures"][0]["description"] == ""
    assert run(f"library update-item {lib} {item} --figure img_001.png --original").success
    assert run(f"library figures {lib} {item}").data["figures"][0] == seen.json()["figures"][0]
    for refused in ("", "--figure img_001.png", "--description x", "--figure img_001.png --description x --original"):
        assert not run(f"library update-item {lib} {item} {refused}").success, refused


def test_legatus_reads_documents_and_saved_results_with_current_access(school):
    from fastapi import HTTPException
    from lamb.aac import document_sources
    from lamb.aac.result_authority import authority, require_current_authority
    from lamb.auth_context import AuthContext, _build_auth_context

    kb = base(school)
    lib, items = library(school, "member", MILLS)
    call(school, "member", "POST", f"/kb/{kb}/documents", library_id=lib, item_ids=items)
    prepare()
    call(school, "member", "PUT", f"/kb/{kb}/share", is_shared=True)

    def auth(who) -> AuthContext:
        return _build_auth_context(school["people"][who][1]["Authorization"].split()[1])

    async def read(who):
        (source,) = await document_sources.list_sources(auth(who), "kb", kb)
        return source, (await document_sources.resolve(auth(who), source, download=True)).content

    source, text = asyncio.run(read("member"))
    assert b"waterwheel" in text and source["title"] == "Mills"
    # A colleague can use the shared Knowledge Base, but cannot open the private Library.
    assert call(school, "colleague", "POST", f"/kb/{kb}/query", query_text="waterwheel").json()["results"]
    assert asyncio.run(document_sources.list_sources(auth("colleague"), "kb", kb)) == []
    with pytest.raises(PermissionError):
        asyncio.run(document_sources.resolve(auth("colleague"), source, download=True))
    with pytest.raises(HTTPException):
        asyncio.run(document_sources.list_sources(auth("stranger"), "kb", kb))

    for command, identity in (("kb.query", kb), ("library.items", lib)):
        origin = {"command": command, "authority": authority(command, [identity], {"success": True, "data": {}})}
        require_current_authority(auth("member"), origin)
        with pytest.raises(PermissionError):
            require_current_authority(auth("stranger"), origin)
    assert authority("kb.query", ["../7"], {}) is None


def test_creator_can_explain_every_problem():
    import json
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    texts = json.loads((root / "frontend/svelte-app/src/lib/locales/en.json").read_text())["knowledge"]["problem"]
    code = "".join((root / "backend/lamb/knowledge" / name).read_text() for name in ("worker.py", "embeddings.py"))
    used = set(re.findall(r'(?:EmbeddingError\(|_fail, job, |= "failed", |problem=)"(\w+)"', code))
    assert {"no_text", "import_failed", "no_access", "unavailable"} <= used
    assert used <= set(texts)


def test_the_organization_chooses_a_model_that_answers(school):
    route, admin = "/creator/admin/org-admin/settings/embeddings", school["people"]["orgadmin"][1]
    client = school["client"]
    assert client.get(route, headers=school["people"]["member"][1]).status_code == 403
    assert client.get(route, headers=admin).json() == {
        "chosen": {"provider": "openai", "model": "text-embedding-3-small"}, "providers": {"openai": "text-embedding-3-small"}}
    before = base(school)
    # One that the organization has not configured, and one that does not answer.
    refused = client.put(route, headers=admin, json={"provider": "ollama"})
    assert (refused.status_code, refused.json()["detail"]) == (422, "not_configured")
    school["down"] = True
    assert client.put(route, headers=admin, json={"provider": "openai", "model": "large"}).json()["detail"] == "unavailable"
    school["down"] = False
    saved = client.put(route, headers=admin, json={"provider": "openai", "model": " large "})
    assert saved.json()["chosen"] == {"provider": "openai", "model": "large"}
    kept, new = (call(school, "member", "GET", f"/kb/{kb}").json()["settings"]["embedding"]["model"]
                 for kb in (before, base(school)))
    assert (kept, new) == ("text-embedding-3-small", "large")


def test_the_teacher_sees_what_a_removal_would_affect(school):
    lib, (item, unused) = library(school, "member", MILLS, BIRDS, shared=True)
    for who in ("member", "colleague"):
        call(school, who, "POST", f"/kb/{base(school, who)}/documents", library_id=lib, item_ids=[item])

    def uses(who, query=""):
        return school["client"].get(f"/creator/libraries/{lib}/uses{query}", headers=school["people"][who][1])

    assert uses("member").json() == uses("member", f"?item_id={item}").json() == {
        "knowledge_bases": ["Rivers"], "others": 1, "assistants": [], "other_assistants": 0}
    assert uses("member", f"?item_id={unused}").json() == {
        "knowledge_bases": [], "others": 0, "assistants": [], "other_assistants": 0}
    assert uses("colleague").status_code == 403


def test_legatus_imports_the_file_that_its_user_attached(school, tmp_path, monkeypatch):
    from lamb.aac import files
    from lamb.aac.approvals import basic_values

    monkeypatch.setattr(files, "ROOT", tmp_path)

    def attach(who, name="birds v2.md", text=BIRDS):
        sent = school["client"].post("/creator/aac/files", headers=school["people"][who][1],
                                     files={"file": (name, text.encode())})
        assert sent.status_code == 200, sent.text
        return sent.json()["path"]

    shell = legatus(school)
    shell.user_id = school["people"]["member"][0]["id"]
    lib, _ = library(school, "member", MILLS)
    mine, theirs = attach("member"), attach("colleague")

    def run(reference, options='--title "Birds of the delta"'):
        return asyncio.run(shell.execute(f"lamb library upload {lib} {reference} {options}"))

    def card(reference):
        return basic_values({"command": f'lamb library upload {lib} {reference} --title "Birds of the delta"',
                             "names": asyncio.run(shell.resource_names("library.upload", [lib, reference]))}, "ca")

    # The title is the same for both. The name of the file tells them apart.
    for reference, name in ((mine, "birds v2.md"), (attach("member", "mills draft.md", MILLS), "mills draft.md")):
        shown = card(reference).replace("\\", "").replace("*", "")
        assert all(text in shown for text in ("Importar el fitxer adjunt", name, "Títol nou: Birds of the delta")), shown
        assert reference not in shown and lib not in shown, shown
    assert theirs in card(theirs).replace("\\", ""), "Nothing about a file of someone else"
    done = run(mine)
    assert done.success, done.error
    item = library_operations.get_item(lib, done.data["item_id"])
    assert (item["title"], item["original_filename"]) == ("Birds of the delta", "birds v2.md")
    assert run(mine).data["already_present"]

    for reference in ("/etc/passwd", "notes.md", f"{mine}/../x.md", "../" + mine):
        assert "Hold your horses" in run(reference).error, reference
    assert "must belong to the authenticated user" in run(theirs).error
    assert "--title" in run(mine, "").error
