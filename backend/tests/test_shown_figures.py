"""A student sees the figure that an answer names, inside their own conversation and nowhere else (#652)."""
import json

import pytest

from lamb import figure_links
from lamb.completions import main as runner
from lamb.library import settings
from lamb.lti_activity_manager import LtiActivityManager
from lamb.modules.chat.service import ChatModuleService
from tests.test_admin_keys import place  # noqa: F401
from tests.test_fixed_document import tutor
from tests.test_knowledge_bases_in_lamb import base, call, library, prepare, school  # noqa: F401
from tests.test_student_uploads import enter, new_chat, send

GUIDE = "# Mills\n\nThe waterwheel turns the millstone.\n\n![A wheel](images/img_001.png) ![](images/img_002.png)"
PICTURE = b"\x89PNG\r\n\x1a\n synthetic"


@pytest.fixture
def lesson(school, monkeypatch, request):  # noqa: F811
    """An activity whose assistant searches a Knowledge Base with a figure. The model answers with ``answer``."""
    owner = getattr(request, "param", "member")
    lib, (item,) = library(school, owner, GUIDE, shared=owner != "member")
    folder = settings.CONTENT_DIR / str(school["orgs"]["home"]) / lib / item / "content" / "images"
    folder.mkdir()
    for number in (1, 2):
        (folder / f"img_00{number}.png").write_bytes(PICTURE)
    kb = base(school)
    call(school, "member", "POST", f"/kb/{kb}/documents", library_id=lib, item_ids=[item])
    prepare()
    code = figure_links.code(item, "img_001.png")
    state = {"asked": [], "answer": f"Look: ![A wheel](figure:{code}) ![Invented](figure:{'0' * 12})", "code": code,
             "lib": lib, "item": item, "kb": kb}
    original = runner.load_and_validate_plugins

    async def connector(messages, **_):
        state["asked"].append(messages)

        async def stream():
            for part in (state["answer"][:20], state["answer"][20:]):
                yield "data: " + json.dumps({"choices": [{"delta": {"content": part}, "finish_reason": None}]}) + "\n\n"
            yield "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]}) + "\n\ndata: [DONE]\n\n"
        return stream()

    def plugins(config):
        pps, connectors, rag = original(config)
        return pps, {**connectors, config["connector"]: connector}, rag

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)
    state["assistant"] = tutor(school, None, kb)
    state["activity"] = LtiActivityManager().configure_activity(
        f"figures-{item}", school["orgs"]["home"], [state["assistant"]], school["people"]["member"][0]["email"],
        activity_name="Mills", chat_visibility_enabled=False)
    return {**school, **state, "state": state}


def ask(lesson, api, cid, text="Which waterwheel?"):
    answer, _ = send(lesson, api, cid, text)
    assert answer.status_code == 200 and '"done"' in answer.text.replace(" ", ""), answer.text
    return lesson["client"].get(f"{api}/chats/{cid}").json()["messages"]


def test_the_figure_opens_only_in_the_conversation_that_shows_it(lesson):
    client, code = lesson["client"], lesson["code"]
    api = enter(lesson, "ana")
    cid = new_chat(lesson, api, "assistant")
    said = ask(lesson, api, cid)[-1]
    prompt = lesson["state"]["asked"][-1][-1]["content"]
    # The model may link the figure that has a description. It never gets the place of the file.
    assert f"![A wheel](figure:{code})" in prompt and figure_links.REQUEST in prompt
    assert prompt.count("(figure:") == 2 and "images/" not in prompt and lesson["item"] not in prompt
    assert said["content"] == lesson["answer"] and said["figures"] == [{"code": code, "source": "Mills"}]

    figure = f"{api}/chats/{cid}/figures/{code}"
    seen = client.get(figure)
    assert (seen.status_code, seen.content, seen.headers["content-type"]) == (200, PICTURE, "image/png")
    assert (seen.headers["x-content-type-options"], seen.headers["cache-control"]) == ("nosniff", "no-store")
    for other in ("0" * 12, figure_links.code(lesson["item"], "img_002.png"), "img_001.png"):
        assert client.get(f"{api}/chats/{cid}/figures/{other}").status_code == 404
    # Another conversation, another student and nobody at all.
    assert client.get(f"{api}/chats/{new_chat(lesson, api, 'assistant')}/figures/{code}").status_code == 404
    enter(lesson, "berta")
    assert client.get(figure).status_code == 404
    client.cookies.clear()
    assert client.get(figure).status_code == 401
    # The teacher reads the description in the transcript.
    shown = json.dumps(ChatModuleService().get_dashboard_chat_detail(lesson["activity"], cid))
    assert "[Figure: A wheel]" in shown and "figure:" not in shown


def test_a_figure_that_is_withdrawn_no_longer_opens(lesson):
    client, code = lesson["client"], lesson["code"]
    root = f"/creator/libraries/{lesson['lib']}/items/{lesson['item']}"
    member = lesson["people"]["member"][1]
    api = enter(lesson, "carla")
    cid = new_chat(lesson, api, "assistant")
    ask(lesson, api, cid)
    figure = f"{api}/chats/{cid}/figures/{code}"

    def describe(words):
        assert client.put(root, headers=member, json={"figures": {"img_001.png": words}}).status_code == 200

    describe("")
    assert client.get(figure).status_code == 404
    describe(None)
    assert client.get(figure).status_code == 200
    assert client.delete(root, headers=member).status_code == 200
    assert client.get(figure).status_code == 404


def test_other_readers_are_not_offered_links(lesson):
    from lamb import access_keys, conversations
    from contextlib import closing
    db = lesson["db"]
    key = access_keys.for_activity(db, lesson["activity"]["id"])
    with closing(db.get_connection()) as connection, connection:
        cid = conversations.new(connection.cursor(), db.table_prefix, key, lesson["assistant"])

    async def turn():
        async for _ in await conversations.turn(db, key, cid, "Which waterwheel?", 0, "11111111-1111-4111-8111-111111111111"):
            pass

    import asyncio
    asyncio.run(turn())
    prompt = lesson["state"]["asked"][-1][-1]["content"]
    assert "[Figure: A wheel]" in prompt and "figure:" not in prompt


def test_a_teacher_sees_the_figure_in_their_own_test_chat(lesson):
    client, code, people = lesson["client"], lesson["code"], lesson["people"]
    member = people["member"][1]
    ask_url = f"/creator/assistant/{lesson['assistant']}/chat/completions"

    def test_chat(**more):
        body = {"messages": [{"role": "user", "content": "Which waterwheel?"}], "stream": True, **more}
        answer = client.post(ask_url, headers=member, json=body)
        assert answer.status_code == 200, answer.text
        return answer.headers.get("x-chat-id"), lesson["state"]["asked"][-1][-1]["content"]

    cid, prompt = test_chat(show_figures=True)
    assert f"![A wheel](figure:{code})" in prompt
    chat = f"/creator/chats/{cid}"
    said = client.get(chat, headers=member, params={"figures": True}).json()["messages"][-1]
    assert said["content"] == lesson["answer"] and said["figures"] == [{"code": code, "source": "Mills"}]
    # The command line and LEGATUS read the description.
    plain = client.get(chat, headers=member).json()["messages"][-1]
    assert "[Figure: A wheel]" in plain["content"] and "figure:" not in plain["content"] and not plain["figures"]

    seen = client.get(f"{chat}/figures/{code}", headers=member)
    assert (seen.status_code, seen.content, seen.headers["content-type"]) == (200, PICTURE, "image/png")
    assert (seen.headers["x-content-type-options"], seen.headers["cache-control"]) == ("nosniff", "no-store")
    assert client.get(f"{chat}/figures/{'0' * 12}", headers=member).status_code == 404
    for name, (_, headers) in people.items():
        if name != "member":
            assert client.get(f"{chat}/figures/{code}", headers=headers).status_code == 404, name
    assert client.get(f"{chat}/figures/{code}").status_code in (401, 403)

    # Nobody else is offered links: a caller that did not ask, or whose conversation is not kept.
    for more in ({}, {"show_figures": True, "persist_chat": False}):
        _, prompt = test_chat(**more)
        assert "[Figure: A wheel]" in prompt and "figure:" not in prompt


def test_a_student_reads_the_name_without_the_account_number():
    from lamb.modules.chat.student import named
    names = lambda *full: [item["name"] for item in named([{"id": n, "name": name} for n, name in enumerate(full)])]
    assert names("12_mill_tutor", "guide") == ["mill_tutor", "guide"]
    # Two teachers can use the same name in one activity.
    assert names("12_tutor", "15_tutor", "15_lab") == ["12_tutor", "15_tutor", "lab"]
    assert names("12_") == ["12_"]


def documents(lesson, enabled):
    from tests.test_fixed_document import save
    assistant = lesson["db"].get_assistant_by_id(lesson["assistant"])
    settings = json.loads(assistant.metadata)
    settings["capabilities"] = {"cited_documents": enabled}
    changed = save(lesson, "member", assistant.id, metadata=settings, RAG_collections=lesson["kb"])
    assert changed.status_code == 200, changed.text


@pytest.fixture
def uploaded(lesson):
    from lamb.library.database.connection import get_session_direct
    from lamb.library.database.models import ContentItem, KnowledgePassage, KnowledgeSource
    item = lesson["item"]
    folder = settings.CONTENT_DIR / str(lesson["orgs"]["home"]) / lesson["lib"] / item / "original"
    folder.mkdir()
    with get_session_direct() as db:
        db.get(ContentItem, item).original_filename = "wheel.pdf"
        for passage in db.query(KnowledgePassage).join(KnowledgeSource).filter(KnowledgeSource.item_id == item):
            passage.first_page = passage.last_page = 7
        db.commit()
    path = folder / "wheel.pdf"
    path.write_bytes(b"%PDF-1.7 synthetic")
    code = figure_links.code(item, "document:7")
    lesson["state"]["answer"] += f" [Mills, p. 7](document:{code})"
    return path, code


def test_open_only_the_cited_original_in_this_student_chat(lesson, uploaded):
    path, code = uploaded
    client = lesson["client"]
    api = enter(lesson, "ana")
    cid = new_chat(lesson, api, "assistant")
    link = f"{api}/chats/{cid}/documents/{code}"
    # A model guessing the exact code cannot grant access, even if the option changes later.
    ask(lesson, api, cid)
    prompt = lesson["asked"][-1][-1]["content"]
    assert "(no link)" in prompt and "document:" not in prompt
    documents(lesson, True)
    assert client.get(link).status_code == 404
    other = new_chat(lesson, api, "assistant")
    lesson["state"]["answer"] = "No citation"
    ask(lesson, api, other)
    assert client.get(link.replace(cid, other)).status_code == 404
    lesson["state"]["answer"] = lesson["answer"] + f" [Mills, p. 7](document:{code})"
    cid = new_chat(lesson, api, "assistant")
    link = f"{api}/chats/{cid}/documents/{code}"
    said = ask(lesson, api, cid)[-1]
    prompt = lesson["asked"][-1][-1]["content"]
    assert f"[Mills, p. 7](document:{code})" in prompt and lesson["item"] not in prompt
    assert said["documents"] == [{"code": code, "source": "Mills, p. 7"}]
    assert len(said["figures"]) == 1
    seen = client.get(link)
    assert seen.status_code == 200 and seen.content == path.read_bytes()
    assert seen.headers["x-lamb-page"] == "7" and seen.headers["content-type"] == "application/pdf"
    assert seen.headers["content-disposition"].startswith("inline")
    assert seen.headers["cache-control"] == "no-store" and seen.headers["x-content-type-options"] == "nosniff"
    for wrong in (link.replace(code, "0" * 12), link.replace(code, lesson["code"]), link.replace("/documents/", "/figures/")):
        assert client.get(wrong).status_code == 404
    transcript = json.dumps(ChatModuleService().get_dashboard_chat_detail(lesson["activity"], cid))
    assert "Mills, p. 7" in transcript and "document:" not in transcript
    enter(lesson, "berta")
    assert client.get(link).status_code == 404
    client.cookies.clear()
    assert client.get(link).status_code == 401


@pytest.mark.parametrize("lesson", ["orgadmin"], indirect=True)
def test_withdraw_a_document_already_cited(lesson, uploaded):
    _, code = uploaded
    documents(lesson, True)
    api = enter(lesson, "ana")
    cid = new_chat(lesson, api, "assistant")
    ask(lesson, api, cid)
    client = lesson["client"]
    link = f"{api}/chats/{cid}/documents/{code}"
    assert client.get(link).status_code == 200
    documents(lesson, False)
    assert client.get(link).status_code == 404
    ask(lesson, api, cid, "Which page was that?")
    prompt = json.dumps(lesson["asked"][-1])
    assert "Mills, p. 7" in prompt and "document:" not in prompt
    documents(lesson, True)
    lesson["db"].toggle_library_sharing(lesson["lib"], False)
    assert client.get(link).status_code == 404
    lesson["db"].toggle_library_sharing(lesson["lib"], True)
    assert client.get(link).status_code == 200
    root = f"/creator/libraries/{lesson['lib']}/items/{lesson['item']}"
    assert client.delete(root, headers=lesson["people"]["orgadmin"][1]).status_code == 200
    assert client.get(link).status_code == 404


def test_original_must_exist_and_web_sources_keep_their_own_address(lesson, uploaded):
    from lamb.library.database.connection import get_session_direct
    from lamb.library.database.models import ContentItem
    path, _ = uploaded
    documents(lesson, True)
    api = enter(lesson, "ana")
    with get_session_direct() as db:
        db.get(ContentItem, lesson["item"]).source_url = "https://example.org/course"
        db.commit()
    ask(lesson, api, new_chat(lesson, api, "assistant"))
    prompt = lesson["asked"][-1][-1]["content"]
    assert "[Mills, p. 7](https://example.org/course)" in prompt and "document:" not in prompt
    with get_session_direct() as db:
        db.get(ContentItem, lesson["item"]).source_url = None
        db.commit()
    path.rename(path.with_suffix(".missing"))
    ask(lesson, api, new_chat(lesson, api, "assistant"))
    prompt = lesson["asked"][-1][-1]["content"]
    assert "Mills, p. 7 (no link)" in prompt and "document:" not in prompt


def test_creator_opens_own_citation_and_other_readers_get_words(lesson, uploaded):
    from lamb.library.database.connection import get_session_direct
    from lamb.library.database.models import ContentItem
    path, code = uploaded
    path = path.rename(path.with_suffix(".html"))
    path.write_bytes(b"<h1>Course</h1>")
    with get_session_direct() as db:
        db.get(ContentItem, lesson["item"]).original_filename = path.name
        db.commit()
    documents(lesson, True)
    client = lesson["client"]
    member = lesson["people"]["member"][1]
    route = f"/creator/assistant/{lesson['assistant']}/chat/completions"
    body = {"messages": [{"role": "user", "content": "Which mill?"}], "stream": True}
    assert client.post(route, headers=member, json=body).status_code == 200
    assert "document:" not in lesson["asked"][-1][-1]["content"]
    response = client.post(route, headers=member, json={**body, "show_figures": True})
    chat = "/creator/chats/" + response.headers["x-chat-id"]
    plain = client.get(chat, headers=member).json()["messages"][-1]
    assert "Mills, p. 7" in plain["content"] and "document:" not in plain["content"] and not plain["documents"]
    linked = client.get(chat + "?figures=true", headers=member).json()["messages"][-1]
    assert linked["documents"] == [{"code": code, "source": "Mills, p. 7"}]
    link = f"{chat}/documents/{code}"
    file = client.get(link, headers=member)
    assert file.content == path.read_bytes()
    assert file.headers["content-type"] == "application/octet-stream"
    assert file.headers["content-disposition"].startswith("attachment")
    assert file.headers["x-content-type-options"] == "nosniff"
    assert client.get(link, headers=lesson["people"]["colleague"][1]).status_code == 404
    documents(lesson, False)
    assert client.get(link, headers=member).status_code == 404
