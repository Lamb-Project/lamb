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
    """An activity with a fixed document, search or both. The model answers with ``answer``."""
    mode = getattr(request, "param", "search")
    fixed = mode != "search"
    lib, (item,) = library(school, "colleague" if fixed else "member", GUIDE, shared=fixed)
    folder = settings.CONTENT_DIR / str(school["orgs"]["home"]) / lib / item / "content" / "images"
    folder.mkdir()
    for number in (1, 2):
        (folder / f"img_00{number}.png").write_bytes(PICTURE)
    kb = None
    if mode != "fixed":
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
    state["assistant"] = tutor(school, item if fixed else None, kb)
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


@pytest.mark.parametrize("lesson", ["fixed"], indirect=True)
def test_older_text_snapshot_never_borrows_a_new_picture(lesson, monkeypatch):
    from lamb.completions import fixed_document

    api = enter(lesson, "joan")
    cid = new_chat(lesson, api, "assistant")
    old = "The teacher chose this document for every answer.\n<document>Old text</document>"
    monkeypatch.setattr(fixed_document, "_kept", lambda item, digest: old)
    ask(lesson, api, cid)
    system = lesson["asked"][-1][0]["content"]
    assert old in system and "figure:" not in system
    assert lesson["client"].get(f"{api}/chats/{cid}/figures/{lesson['code']}").status_code == 404


@pytest.mark.parametrize("lesson", ["fixed", "both"], indirect=True)
def test_fixed_figures_use_the_first_caption_and_current_permission(lesson):
    db, client, code = lesson["db"], lesson["client"], lesson["code"]
    api = enter(lesson, "joan")
    cid = new_chat(lesson, api, "assistant")
    url = f"{api}/chats/{cid}/figures/{code}"
    root = f"/creator/libraries/{lesson['lib']}/items/{lesson['item']}"
    owner = lesson["people"]["colleague"][1]

    def correct(caption):
        assert client.put(root, headers=owner, json={"figures": {"img_001.png": caption}}).is_success

    assert ask(lesson, api, cid)[-1]["figures"] == [{"code": code, "source": "Mills"}]
    system, question = lesson["asked"][-1]
    assert system["role"] == "system" and f"![A wheel](figure:{code})" in system["content"]
    assert figure_links.REQUEST in system["content"] and "images/" not in system["content"]
    assert question["role"] == "user" and code not in question["content"] and "millstone" not in question["content"]
    assert client.get(url).content == PICTURE
    assert client.get(f"{api}/chats/{new_chat(lesson, api, 'assistant')}/figures/{code}").status_code == 404

    correct("A waterwheel")
    ask(lesson, api, cid, "Which page?")
    assert lesson["asked"][-1][0] == system
    ask(lesson, api, new_chat(lesson, api, "assistant"))
    assert f"![A waterwheel](figure:{code})" in lesson["asked"][-1][0]["content"]
    correct("")
    assert client.get(url).status_code == 404
    correct(None)
    assert client.get(url).status_code == 200
    db.toggle_library_sharing(lesson["lib"], False)
    assert client.get(url).status_code == 404


@pytest.mark.parametrize("lesson", ["both"], indirect=True)
def test_a_second_document_can_show_its_own_figure_in_the_same_answer(lesson):
    lib, (second,) = library(lesson, "member", "# Axles\n\nWaterwheel axle. ![An axle](images/img_001.png)")
    folder = settings.CONTENT_DIR / str(lesson["orgs"]["home"]) / lib / second / "content" / "images"
    folder.mkdir()
    (folder / "img_001.png").write_bytes(PICTURE + b"second")
    call(lesson, "member", "POST", f"/kb/{lesson['kb']}/documents", library_id=lib, item_ids=[second])
    prepare()
    code = figure_links.code(second, "img_001.png")
    lesson["state"]["answer"] += f" ![An axle](figure:{code})"
    api = enter(lesson, "carla")
    cid = new_chat(lesson, api, "assistant")
    ask(lesson, api, cid, "Which waterwheel axle?")
    system, question = lesson["asked"][-1]
    assert lesson["code"] in system["content"] and code in question["content"]
    assert figure_links.REQUEST in system["content"] and figure_links.REQUEST not in question["content"]
    url = f"{api}/chats/{cid}/figures/"
    assert lesson["client"].get(url + lesson["code"]).content == PICTURE
    assert lesson["client"].get(url + code).content == PICTURE + b"second"


@pytest.mark.parametrize("lesson", ["fixed", "both"], indirect=True)
def test_fixed_pictures_go_to_vision_once_per_turn_only_with_both_permissions(lesson):
    db, org = lesson["db"], lesson["orgs"]["home"]
    config = db.get_organization_by_id(org)["config"]
    assistant = db.get_assistant_by_id(lesson["assistant"])
    assistant.api_callback = json.dumps({**json.loads(assistant.api_callback), "connector": "openai",
                                         "capabilities": {"vision": True, "retrieved_images": True}})
    assert db.update_assistant(assistant.id, assistant)
    api = enter(lesson, "anna")
    cid = new_chat(lesson, api, "assistant")
    for allowed in (True, True, False):
        config["setups"]["default"]["library"] = {"retrieved_images": allowed}
        db.update_organization_config(org, config)
        ask(lesson, api, cid)
        sent = lesson["asked"][-1]
        assert "data:image/" not in str(sent[:-1])
        # One described and one undescribed picture. Only the described one has a chat link.
        assert str(sent[-1]).count("data:image/png;base64,") == (2 if allowed else 0)
        assert sent[0]["content"].count("](figure:") == 2  # one link and the example


@pytest.mark.parametrize("lesson", ["search", "fixed"], indirect=True)
def test_a_teacher_sees_the_figure_in_their_own_test_chat(lesson):
    client, code, people = lesson["client"], lesson["code"], lesson["people"]
    member = people["member"][1]
    ask_url = f"/creator/assistant/{lesson['assistant']}/chat/completions"

    def test_chat(**more):
        body = {"messages": [{"role": "user", "content": "Which waterwheel?"}], "stream": True, **more}
        answer = client.post(ask_url, headers=member, json=body)
        assert answer.status_code == 200, answer.text
        messages = lesson["state"]["asked"][-1]
        return answer.headers.get("x-chat-id"), messages[-1 if lesson["kb"] else 0]["content"]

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
