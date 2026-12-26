"""An assistant leaves the old KB Server, or its single file, and can go back (#665)."""
import asyncio
from itertools import chain, repeat
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from creator_interface import legacy_knowledge, legacy_move_router
from lamb import uploaded_files
from lamb.knowledge import worker
from lamb.lamb_classes import Assistant
from lamb.library import plugins
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ImportJob
from lamb.library.tasks import worker as library_worker
from tests.test_admin_keys import place  # noqa: F401
from tests.test_knowledge_bases_in_lamb import legatus, prepare, school  # noqa: F401
from tests.test_old_kb_server import SECRET, old  # noqa: F401

RIVERS = "# Rivers\n\nThe Segre joins the Ebre at Mequinensa."


@pytest.fixture
def both(place, monkeypatch, request):  # noqa: F811
    """A school with the old KB Server and with the Library."""
    owned = legacy_knowledge.owned
    request.getfixturevalue("school")
    server = request.getfixturevalue("old")
    monkeypatch.setattr(legacy_knowledge, "owned", owned)
    plugins.discover()
    return server


def ask(place, who, method, route, **body):  # noqa: F811
    answer = place["client"].request(method, "/creator" + route, headers=place["people"][who][1],
                                     **({"json": body} if body or method == "POST" else {}))
    assert SECRET not in answer.text
    return answer


def convert():
    with get_session_direct() as db:
        waiting = [job.id for job in db.query(ImportJob).filter(ImportJob.status == "pending")]
    for job in waiting:
        asyncio.run(library_worker._process_job_async(job))


def work():
    """What the background does: convert the documents and prepare their passages."""
    convert()
    prepare()


def base(place, server, who="member", shared=False):  # noqa: F811
    number = server.add(place["people"][who][0]["id"], description="Unit 3")
    folder = f"{who}/rivers"
    server.files[int(number)] = [
        {"id": 11, "original_filename": "Els rius.md", "status": "completed", "file_path": f"/app/static/{folder}/a.md",
         "file_url": "http://elsewhere.invalid/static/a.md", "plugin_name": "simple_ingest",
         "plugin_params": {"citation": "By a teacher", "api_key": SECRET}},
        {"id": 12, "original_filename": "https://birds.test/swallow", "status": "completed",
         "file_path": f"/app/static/{folder}/b.md", "file_url": "https://birds.test/swallow", "plugin_name": "url_ingest",
         "plugin_params": {"urls": ["https://birds.test/swallow"]}},
        {"id": 13, "original_filename": "broken.pdf", "status": "failed", "file_path": "", "plugin_params": None}]
    server.public[f"{folder}/a.md"] = RIVERS.encode()
    server.texts[12] = "# Swallow\n\nIt returns from Africa in the spring.\nfrom Africa in the spring. It nests in barns."
    ask(place, who, "GET", "/knowledgebases/user")
    if shared:
        assert ask(place, who, "PUT", f"/knowledgebases/kb/{number}/share", is_shared=True).status_code == 200
    return number


def tutor(place, who="member", collections="", **metadata):  # noqa: F811
    user = place["people"][who][0]
    owner = user.get("email") or user["user_email"]
    made = place["db"].add_assistant(Assistant(
        name=f"{user['id']}_Tutor_{uuid4()}", organization_id=place["orgs"]["home"],
        owner=owner, description="", api_callback=json.dumps({"connector": "openai", "llm": "gpt-x", **metadata}),
        system_prompt="Be kind", prompt_template="{context} {user_input}", pre_retrieval_endpoint="",
        post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=4, RAG_collections=collections))
    assert made
    return made


def config(place, aid):  # noqa: F811
    row = place["db"].get_assistant_by_id(aid)
    return row.RAG_collections, json.loads(row.api_callback)


def move(place, who, aid, step="", **body):  # noqa: F811
    return ask(place, who, "POST" if step else "GET", f"/assistant/{aid}/move" + (step and "/" + step), **body)


def test_an_assistant_moves_and_goes_back(place, both):  # noqa: F811
    number = base(place, both)
    aid = tutor(place, collections=number, rag_processor="simple_rag", quota={"enabled": False})
    before = config(place, aid)
    state = move(place, "member", aid).json()
    (source,) = state["sources"]
    assert state["legacy"] and not state["can_switch"] and not state["can_go_back"] and state["to_copy"] == 2
    assert [(row["id"], row["status"]) for row in source["files"]] == [("11", "waiting"), ("12", "waiting"), ("13", "left_out")]
    assert move(place, "member", aid, "switch").status_code == 409

    state = move(place, "member", aid, "prepare")
    assert state.status_code == 200, state.text
    (source,) = state.json()["sources"]
    assert state.json()["to_copy"] == 0 and source["waiting"] == 2 and not state.json()["can_switch"]
    assert config(place, aid) == before
    work()
    state = move(place, "member", aid).json()
    (source,) = state["sources"]
    assert state["can_switch"] and not state["missing"], source
    assert [row.get("note") for row in source["files"]] == [["citation"], ["saved_text"], None]
    new = source["new_kb_id"]
    shown = ask(place, "member", "GET", f"/knowledgebases/kb/{new}").json()
    assert (shown["name"], shown["description"], shown["legacy"], shown["is_shared"]) == ("Physics", "Unit 3", False, False)
    asked = ask(place, "member", "POST", f"/knowledgebases/kb/{new}/query", query_text="swallow Africa").json()["results"]
    assert asked[0]["data"].count("Africa") == 1 and asked[0]["metadata"]["source_url"] == "https://birds.test/swallow"

    # Again: nothing is copied twice.
    again = move(place, "member", aid, "prepare").json()["sources"][0]
    assert again["new_kb_id"] == new and again["library_id"] == source["library_id"] and again["ready"] == 2
    assert len(ask(place, "member", "GET", f"/libraries/{again['library_id']}/items").json()["items"]) == 2

    switched = move(place, "member", aid, "switch")
    assert switched.status_code == 200, switched.text
    assert not switched.json()["legacy"] and switched.json()["can_go_back"]
    collections, metadata = config(place, aid)
    assert (collections, metadata["rag_processor"], metadata["llm"]) == (new, "context_aware_rag", "gpt-x")
    assert place["db"].get_assistant_by_id(aid).system_prompt == "Be kind"
    # Another edit survives going back.
    metadata["llm"] = "gpt-y"
    with place["db"].get_connection() as c:
        c.execute(f"UPDATE {place['db'].table_prefix}assistants SET api_callback=? WHERE id=?", (json.dumps(metadata), aid))
    assert move(place, "member", aid, "back").json()["legacy"]
    collections, metadata = config(place, aid)
    assert (collections, metadata["rag_processor"], metadata["llm"]) == (number, "simple_rag", "gpt-y")
    assert move(place, "member", aid, "back").status_code == 409
    # And it can move again, without copying.
    assert move(place, "member", aid, "switch").status_code == 200
    ask(place, "member", "DELETE", f"/knowledgebases/kb/{number}")
    assert move(place, "member", aid, "back").status_code == 409


def test_a_lost_file_needs_the_teachers_word(place, both):  # noqa: F811
    number = base(place, both)
    both.texts.clear()
    aid = tutor(place, collections=number, rag_processor="hierarchical_rag")
    move(place, "member", aid, "prepare")
    work()
    state = move(place, "member", aid).json()
    lost = state["sources"][0]["files"][1]
    assert state["can_switch"] and state["missing"] and lost["status"] == "failed" and "neither" in lost["problem"]
    assert move(place, "member", aid, "switch").status_code == 409
    # It is found later: a new attempt copies only that one.
    both.texts[12] = "It returns."
    assert move(place, "member", aid, "prepare").json()["sources"][0]["failed"] == 0
    both.texts.clear()
    work()
    assert move(place, "member", aid, "switch", accept_missing=True).status_code == 200


def test_the_old_server_down_loses_nothing(place, both):  # noqa: F811
    number = base(place, both)
    aid = tutor(place, collections=number, rag_processor="simple_rag")
    both.fail = 500
    assert move(place, "member", aid, "prepare").status_code == 502
    both.fail = None
    assert move(place, "member", aid, "prepare").json()["sources"][0]["failed"] == 0


def test_a_colleague_moves_a_shared_one(place, both):  # noqa: F811
    number = base(place, both, shared=True)
    aid = tutor(place, "colleague", number, rag_processor="simple_rag")
    state = move(place, "colleague", aid, "prepare").json()
    assert state["sources"][0]["problem"] == "colleague" and not state["can_switch"]
    assert ask(place, "colleague", "POST", f"/knowledgebases/kb/{number}/move").status_code == 403
    assert ask(place, "stranger", "POST", f"/knowledgebases/kb/{number}/move").status_code == 404
    assert ask(place, "member", "POST", f"/knowledgebases/kb/{number}/move").status_code == 200
    work()
    new = ask(place, "member", "GET", f"/knowledgebases/kb/{number}/move").json()["new_kb_id"]
    assert move(place, "colleague", aid).json()["can_switch"]
    assert ask(place, "member", "PUT", f"/knowledgebases/kb/{new}/share", is_shared=False).status_code == 200
    assert move(place, "colleague", aid, "switch").status_code == 409
    ask(place, "member", "PUT", f"/knowledgebases/kb/{new}/share", is_shared=True)
    assert move(place, "colleague", aid, "switch").status_code == 200
    assert config(place, aid)[0] == new


def test_a_colleague_waits_for_the_whole_copy(place, both, monkeypatch):  # noqa: F811
    number = base(place, both, shared=True)
    aid = tutor(place, "colleague", number, rag_processor="simple_rag")
    route = f"/knowledgebases/kb/{number}/move"

    def seen():
        state = move(place, "colleague", aid).json()
        (source,) = state["sources"]
        assert "files" not in source and "Els rius" not in json.dumps(state)
        return state, source

    # The time of the first call ends after one file.
    clock = chain([0, 0], repeat(100))
    monkeypatch.setattr(legacy_move_router, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    assert ask(place, "member", "POST", route).json()["to_copy"] == 1
    work()
    state, source = seen()
    assert (source["problem"], source["ready"], source["waiting"]) == ("colleague", 1, 1) and not state["can_switch"]
    assert state["to_copy"] == 0  # Nothing that this teacher can copy.
    assert move(place, "colleague", aid, "switch", accept_missing=True).status_code == 409

    both.texts[12] = ""
    assert ask(place, "member", "POST", route).json()["failed"] == 1
    state, source = seen()
    assert (source["problem"], source["failed"]) == (None, 1) and state["can_switch"] and state["missing"]
    assert move(place, "colleague", aid, "switch").status_code == 409
    assert move(place, "colleague", aid, "switch", accept_missing=True).status_code == 200


def test_a_document_in_preparation_is_not_a_missing_one(place, both):  # noqa: F811
    number = base(place, both, shared=True)
    mine = tutor(place, collections=number, rag_processor="simple_rag")
    theirs = tutor(place, "colleague", number, rag_processor="simple_rag")
    move(place, "member", mine, "prepare")
    convert()
    assert worker._claim()
    for who, aid in (("member", mine), ("colleague", theirs)):
        state = move(place, who, aid).json()
        (source,) = state["sources"]
        assert (source["waiting"], source["failed"], source["problem"]) == (2, 0, None)
        assert not state["can_switch"] and not state["missing"]
        assert move(place, who, aid, "switch", accept_missing=True).status_code == 409


def test_only_the_owner_moves_an_assistant(place, both):  # noqa: F811
    aid = tutor(place, collections=base(place, both), rag_processor="simple_rag")
    for who, answer in (("stranger", 404), ("colleague", 403), ("orgadmin", 403)):
        for step in ("", "prepare", "switch", "back"):
            assert move(place, who, aid, step).status_code == answer, (who, step)


def test_a_single_file_becomes_a_knowledge_base(place, both, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(uploaded_files, "ROOT", tmp_path)
    owner = str(place["people"]["member"][0]["id"])
    (tmp_path / owner).mkdir()
    (tmp_path / owner / "rivers.md").write_text(RIVERS)
    reference = f"{owner}/rivers.md"
    aid = tutor(place, rag_processor="single_file_rag", file_path=reference)
    state = move(place, "member", aid, "prepare").json()
    assert state["to_copy"] == 0 and state["sources"][0]["waiting"] == 1, state
    work()
    done = move(place, "member", aid, "switch")
    assert done.status_code == 200, done.text
    collections, metadata = config(place, aid)
    assert metadata["rag_processor"] == "context_aware_rag" and metadata["file_path"] == ""
    found = ask(place, "member", "POST", f"/knowledgebases/kb/{collections}/query", query_text="Segre").json()["results"]
    assert "Mequinensa" in found[0]["data"]
    move(place, "member", aid, "back")
    assert config(place, aid) == ("", {**metadata, "rag_processor": "single_file_rag", "file_path": reference})
    move(place, "member", aid, "switch")
    (tmp_path / owner / "rivers.md").unlink()
    assert move(place, "member", aid, "back").status_code == 409

    (tmp_path / owner / "map.png").write_bytes(b"x")
    picture = tutor(place, rag_processor="single_file_rag", file_path=f"{owner}/map.png")
    state = move(place, "member", picture, "prepare").json()
    assert state["sources"][0]["problem"] == "picture" and not state["can_switch"]
    assert move(place, "member", tutor(place, rag_processor="no_rag"), "prepare").status_code == 409


def test_legatus_moves_an_assistant_with_approval(place, both):  # noqa: F811
    from lamb.aac.approvals import basic_values
    from lamb.aac.authorization import DEFAULT_POLICY

    aid = tutor(place, collections=base(place, both), rag_processor="simple_rag")
    shell = legatus(place)

    def run(command):
        result = asyncio.run(shell.execute(f"lamb assistant {command}"))
        assert result.success, result.error
        return result.data

    assert run(f"move {aid}")["to_copy"] == 2
    assert run(f"move-prepare {aid}")["to_copy"] == 0
    work()
    assert run(f"move-switch {aid}")["can_go_back"] and config(place, aid)[1]["rag_processor"] == "context_aware_rag"
    assert run(f"move-back {aid}")["legacy"]
    assert DEFAULT_POLICY["assistant.move"] == "auto"
    assert {DEFAULT_POLICY[f"assistant.move-{step}"] for step in ("prepare", "switch", "back")} == {"ask"}
    assert "Fer servir les bases de coneixement noves" in basic_values({"command": f"lamb assistant move-switch {aid}"}, "ca")


def test_repeated_ends_of_passages_are_joined():
    whole = "The river flows down from the mountains to the plain and then it reaches the sea after many days."
    assert legacy_knowledge.without_overlap(whole[:60] + "\n" + whole[30:]) == whole
    for text in ("", "a\nb", "one\n\ntwo\n", "Same line of text here.\n\nOther"):
        assert legacy_knowledge.without_overlap(text) == text
