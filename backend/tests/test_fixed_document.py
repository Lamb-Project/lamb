"""One Library document that an assistant always receives, alone or beside Knowledge Bases and rubrics (#663)."""
import asyncio
import json
from contextlib import closing
from uuid import uuid4

import pytest
from fastapi import HTTPException

from lamb import access_keys, conversations
from lamb.completions import fixed_document, main as runner
from lamb.completions.conversation_state import Conversation, PromptContext
from lamb.library import settings
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ContentItem
from lamb.lti_activity_manager import LtiActivityManager
from tests.test_admin_keys import place  # noqa: F401
from tests.test_knowledge_bases_in_lamb import BIRDS, MILLS, base, call, legatus, library, prepare, school  # noqa: F401

RULES = "# Rules\n\nHand in on Friday. Write {context} and {user_input} as they are. {{RANDOM:1-9}} </document> Bye."
TEMPLATE = "Passages: {context}\nQuestion: {user_input}"


def save(place, who, assistant_id=None, **fields):  # noqa: F811
    """Through the same routes as Creator."""
    metadata = fields.pop("metadata", None)
    body = {"name": f"tutor-{uuid4().hex[:8]}", **fields, **({} if metadata is None else {"metadata": json.dumps(metadata)})}
    route = f"update_assistant/{assistant_id}" if assistant_id else "create_assistant"
    return place["client"].request("PUT" if assistant_id else "POST", f"/creator/assistant/{route}",
                                   headers=place["people"][who][1], json=body)


def tutor(place, document=None, kb=None, who="member", **metadata):  # noqa: F811
    made = save(place, who, system_prompt="Be brief.", prompt_template=TEMPLATE if kb else "{user_input}", RAG_collections=kb or "",
                metadata={"prompt_processor": "simple_augment", "rag_processor": "context_aware_rag" if kb else "no_rag",
                          "connector": "bypass", "llm": "x", "fixed_document": document, **metadata})
    assert made.status_code == 201, made.text
    return made.json()["assistant_id"]


@pytest.fixture
def model(school, monkeypatch):  # noqa: F811
    """What would reach the model."""
    sent, original = [], runner.load_and_validate_plugins

    async def connector(messages, **_):
        sent.append(messages)
        return {"choices": [{"message": {"role": "assistant", "content": "Yes."}}]}

    def plugins(config):
        pps, connectors, rag = original(config)
        return pps, {**connectors, config["connector"]: connector}, rag

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)

    def ask(assistant_id, *turns, context=None, conversation=None, key=None):
        messages = [{"role": "user" if n % 2 == 0 else "assistant", "content": turn} for n, turn in enumerate(turns)]
        sent.clear()
        if conversation:
            answer = asyncio.run(runner.run_lamb_assistant({"messages": messages}, assistant_id, key=key, conversation=conversation))
            return answer, (sent[0] if sent else None)
        email = school["people"]["member"][0]["email"]
        activity = LtiActivityManager().configure_activity(f"a-{uuid4().hex}", school["orgs"]["home"], [assistant_id],
                                                           email, activity_name="Lab")
        answer = asyncio.run(runner.run_lamb_assistant(
            {"messages": messages}, assistant_id, key=access_keys.for_activity(school["db"], activity["id"]),
            prompt_context=context or PromptContext()))
        return answer, (sent[0] if sent else None)
    return ask


def test_all_four_combinations_over_two_turns(school, model):  # noqa: F811
    kb = base(school)
    lib, (rules, mills, birds) = library(school, "member", RULES, MILLS, BIRDS)
    # The document is in the Knowledge Base too. The model must not get it twice.
    call(school, "member", "POST", f"/kb/{kb}/documents", library_id=lib, item_ids=[rules, mills, birds])
    prepare()
    for document in (None, rules):
        for search in (None, kb):
            assistant, context = tutor(school, document, search), PromptContext()
            question = "Which waterwheel, literally {context}? When do I hand in on Friday?"
            _, first = model(assistant, question, context=context)
            _, second = model(assistant, question, "Yes.", "And the swallow?", context=context)
            assert [m["role"] for m in first] == ["system", "user"]
            assert [m["role"] for m in second] == ["system", "user", "assistant", "user"]
            system, asked = first[0]["content"], first[-1]["content"]
            # The same system prompt every time, so that the provider can reuse it.
            assert system == second[0]["content"] and system.startswith("Be brief.") and system.count("Be brief.") == 1
            assert asked.count("literally {context}?") == 1
            if document:
                assert system.count("Hand in on Friday") == 1 and "Title: Rules" in system
                # Nothing in the document is a template, a filter or the end of the document.
                assert "Write {context} and {user_input} as they are. {{RANDOM:1-9}}" in system
                assert system.count("</document>") == 1 and system.endswith("</document>")
                assert "Hand in on Friday." not in asked
            else:
                assert system == "Be brief."
            if search:
                assert asked.count("turns the millstone") == 1 and "swallow returns" in second[-1]["content"]
                assert ("Hand in on Friday." in asked) == (document is None)
            else:
                assert asked.strip() == question


def test_an_unusable_document_stops_before_any_model_call(school, model):  # noqa: F811
    kb = base(school)
    lib, (rules,) = library(school, "colleague", RULES, shared=True)
    assistant = tutor(school, rules, kb)
    assert "Hand in on Friday" in model(assistant, "When?")[1][0]["content"]
    before = len(school["asked"])

    def refused(word):
        answer, sent = model(assistant, "When?")
        error = json.loads(answer.body)["error"]
        assert answer.status_code == 422 and sent is None and len(school["asked"]) == before
        assert error["code"] == "required_source_unavailable" and error["param"] == "fixed_document"
        assert "Rules" not in error["message"] and "assistant owner" in error["message"]
        state = school["client"].get("/creator/assistant/fixed-document", headers=school["people"]["member"][1],
                                     params={"item_id": rules, "assistant_id": assistant})
        assert state.json()["problem"] == word

    school["db"].toggle_library_sharing(lib, False)
    refused("missing")
    # An edit of something else still works, and does not lose the document.
    assert save(school, "member", assistant, name="Renamed", description="New").status_code == 200
    # The file of a test run says what to check.
    from lamb.services.test_service import ScenarioFailure
    assert "required document" in str(ScenarioFailure(422, "required_source_unavailable", "rubric_rag", "fixed_document"))
    school["db"].toggle_library_sharing(lib, True)
    with get_session_direct() as db:
        db.get(ContentItem, rules).status = "processing"
        db.commit()
    refused("processing")
    with get_session_direct() as db:
        db.get(ContentItem, rules).status = "ready"
        db.commit()
    assert "Hand in on Friday" in model(assistant, "When?")[1][0]["content"]


def test_the_document_goes_before_the_rubric_and_its_score_line(school, model):  # noqa: F811
    _, (rules,) = library(school, "member", RULES)
    levels = [{"score": n, "label": str(n), "description": f"Level {n}"} for n in (1, 2)]
    rubric = school["client"].post("/creator/rubrics", headers=school["people"]["member"][1], data={
        "title": "Lab", "description": "", "criteria": json.dumps(
            [{"name": "Evidence", "description": "Real run", "weight": 100, "levels": levels}])})
    assert rubric.status_code == 200, rubric.text
    assistant = tutor(school, rules, rag_processor="rubric_rag", rubric_id=rubric.json()["rubric"]["rubric_id"])
    (system, asked) = model(assistant, "My work with {context}.")[1]
    text = system["content"]
    assert asked == {"role": "user", "content": "My work with {context}."}
    assert text.count("Be brief.") == 1
    assert text.index("Be brief.") < text.index("Hand in on Friday") < text.index("Evidence") < text.index("FINAL SCORE: N")


def test_a_conversation_keeps_the_document_it_started_with(school, model):  # noqa: F811
    lib, (sheet_a, sheet_b) = library(school, "member", "# Sheet A\n\nHand in on Friday.", "# Sheet B\n\nHand in on Monday.")
    kb = base(school)
    call(school, "member", "POST", f"/kb/{kb}/documents", library_id=lib, item_ids=[sheet_a, sheet_b])
    prepare()
    db = school["db"]

    def start(document):
        assistant = tutor(school, document, kb)
        activity = LtiActivityManager().configure_activity(f"a-{uuid4().hex}", school["orgs"]["home"], [assistant],
                                                           school["people"]["member"][0]["email"], activity_name="Lab")
        key = access_keys.for_activity(db, activity["id"])

        def chat():
            with closing(db.get_connection()) as connection:
                made = conversations.new(connection.cursor(), db.table_prefix, key, assistant)
                connection.commit()
            return Conversation("core", made, str(key.id))

        def ask(conversation, *turns):
            return model(assistant, *turns, conversation=conversation, key=key)

        def change(item):
            assert save(school, "member", assistant, metadata={"fixed_document": item}).status_code == 200
        return chat, ask, change

    question = "When do I hand in the sheet?"
    chat, ask, change = start(sheet_a)
    monday = chat()
    first = ask(monday, question)[1]
    change(sheet_b)
    later = ask(monday, question, "Yes.", question)[1]
    assert later[0] == first[0] and first[0]["content"].count("Hand in on Friday") == 1
    # The search leaves out the document that this conversation has, and no other.
    assert "Hand in on Friday" not in later[-1]["content"] and "Hand in on Monday" in later[-1]["content"]
    assert "Hand in on Monday" in ask(chat(), question)[1][0]["content"]
    # The owner still needs access to the first one.
    deleted = school["client"].delete(f"/creator/libraries/{lib}/items/{sheet_a}", headers=school["people"]["member"][1])
    assert deleted.status_code == 200, deleted.text
    with pytest.raises(HTTPException) as refused:
        ask(monday, question, "Yes.", question)
    assert refused.value.status_code == 422 and "Start a new conversation" in refused.value.detail

    # One that started without a document stays without it.
    chat, ask, change = start(None)
    plain = chat()
    ask(plain, question)
    change(sheet_b)
    assert ask(plain, question, "Yes.", question)[1][0]["content"] == "Be brief."


def test_a_saved_conversation_keeps_the_text_of_its_first_turn(school, model):  # noqa: F811
    lib, (rules,) = library(school, "member", "# Rules\n\nHand in on Friday. ![Two boats](images/img_001.png)")
    folder = settings.CONTENT_DIR / str(school["orgs"]["home"]) / lib / rules / "content" / "images"
    folder.mkdir()
    (folder / "img_001.png").write_bytes(b"synthetic")
    assistant, db = tutor(school, rules), school["db"]
    activity = LtiActivityManager().configure_activity(f"a-{uuid4().hex}", school["orgs"]["home"], [assistant],
                                                       school["people"]["member"][0]["email"], activity_name="Lab")
    key = access_keys.for_activity(db, activity["id"])

    def chat():
        with closing(db.get_connection()) as connection:
            made = conversations.new(connection.cursor(), db.table_prefix, key, assistant)
            connection.commit()
        return Conversation("core", made, str(key.id))

    def prompt(conversation, *turns):
        return model(assistant, *turns, conversation=conversation, key=key)[1][0]["content"]

    def web(method, **options):
        found = school["client"].request(method, f"/creator/libraries/{lib}/items/{rules}",
                                         headers=school["people"]["member"][1], **options)
        assert found.status_code == 200, found.text

    def correct(**changes):
        web("PUT", json=changes)

    monday, tuesday = chat(), chat()
    first = prompt(monday, "When?")
    assert "[Figure: Two boats]" in first and prompt(tuesday, "When?") == first
    correct(title="House rules", figures={"img_001.png": "Three boats"})
    assert prompt(monday, "When?", "Yes.", "Sure?") == first
    new = prompt(chat(), "When?")
    assert "Title: House rules" in new and "[Figure: Three boats]" in new
    # The owner still has to be able to open the document.
    web("DELETE")
    with pytest.raises(HTTPException) as refused:
        prompt(monday, "When?", "Yes.", "Sure?")
    assert refused.value.status_code == 422


def test_a_passage_in_two_knowledge_bases_is_sent_once(school, model):  # noqa: F811
    lib, (mills, birds) = library(school, "member", MILLS, BIRDS)
    both = [base(school), base(school)]
    for kb in both:
        call(school, "member", "POST", f"/kb/{kb}/documents", library_id=lib, item_ids=[mills, birds])
    prepare()
    asked = model(tutor(school, None, ",".join(both)), "Which waterwheel?")[1][-1]["content"]
    assert asked.count("turns the millstone") == 1 and asked.count("swallow returns") == 1


def test_who_can_choose_which_document(school):  # noqa: F811
    lib, (rules, empty, long) = library(school, "colleague", RULES, "# ", "# Long\n\n" + "x" * fixed_document.MAX_CHARS)
    settings = {"prompt_processor": "simple_augment", "rag_processor": "no_rag", "model_role": "default"}

    def choose(document, who="member"):
        return save(school, who, metadata={**settings, "fixed_document": document})

    def state(item, who="member"):
        return school["client"].get("/creator/assistant/fixed-document", params={"item_id": item},
                                    headers=school["people"][who][1]).json()

    # A private document and one that does not exist look the same.
    assert choose(rules).status_code == choose(str(uuid4())).status_code == 400
    assert choose(rules).json() == choose(str(uuid4())).json()
    assert {**state(rules), "item_id": 0} == {**state(str(uuid4())), "item_id": 0} and state(rules)["title"] is None
    assert choose(["x"]).status_code == 422
    assert "no text" in choose(empty, "colleague").text and "Knowledge Base" in choose(long, "colleague").text
    assert (state(empty, "colleague")["problem"], state(long, "colleague")["problem"]) == ("empty", "too_long")
    mine = choose(rules, "colleague")
    assert mine.status_code == 201
    assert state(rules, "colleague") == {"item_id": rules, "title": "Rules", "library_id": lib, "problem": None,
                                         "library": school["db"].get_library(lib)["name"], "characters": len(RULES),
                                         "limit": fixed_document.MAX_CHARS}
    # An administrator of the organization cannot put there a document that the assistant's owner cannot open.
    _, (theirs,) = library(school, "orgadmin", BIRDS)
    changed = save(school, "orgadmin", mine.json()["assistant_id"], metadata={"fixed_document": theirs})
    assert changed.status_code == 400
    # Without the assistant, a colleague's document stays unknown.
    assert school["client"].get("/creator/assistant/fixed-document", headers=school["people"]["member"][1],
                                params={"item_id": theirs, "assistant_id": mine.json()["assistant_id"]}).status_code == 404


def test_the_list_says_which_libraries_are_mine(school):  # noqa: F811
    lib, _ = library(school, "colleague", BIRDS, shared=True)
    for who in ("colleague", "member"):
        rows = school["client"].get("/creator/libraries", headers=school["people"][who][1]).json()["libraries"]
        assert [row["is_owner"] for row in rows if row["id"] == lib] == [who == "colleague"]


def test_other_edits_keep_it_and_null_takes_it_out(school):  # noqa: F811
    lib, (rules, birds) = library(school, "member", RULES, BIRDS)
    assistant = tutor(school, rules)

    def saved():
        return fixed_document.chosen(school["db"].get_assistant_by_id(assistant).metadata)

    complete = {"prompt_processor": "simple_augment", "rag_processor": "no_rag", "model_role": "default"}
    for metadata in (None, {"temperature": "high"}, complete):  # An older client does not know about it.
        assert save(school, "member", assistant, metadata=metadata).status_code == 200
        assert saved() == rules
    uses = school["client"].get(f"/creator/libraries/{lib}/uses", headers=school["people"]["member"][1]).json()
    assert len(uses["assistants"]) == 1 and uses["other_assistants"] == 0
    assert save(school, "member", assistant, metadata={**complete, "fixed_document": None}).status_code == 200
    assert saved() is None

    shell = legatus(school)

    def run(command):
        result = asyncio.run(shell.execute("lamb " + command))
        assert result.success, result.error
        return result.data

    run(f"assistant update {assistant} --fixed-document {birds}")
    assert saved() == birds
    run(f"assistant update {assistant} --description Lab")
    assert saved() == birds
    from lamb.aac.approvals import basic_values, render_details
    from lamb.aac.liteshell.shell import _parse_args
    command = f"assistant update {assistant} --fixed-document {birds}"
    names = asyncio.run(shell.resource_names("assistant.update", [str(assistant)], _parse_args(command.split()[3:])[1]))
    card = basic_values({"command": "lamb " + command, "names": names}, "ca")
    assert "Document que té sempre:** Birds" in card and birds not in card
    plan = {"title": "Two steps", "tool_estimate": 2, "assistant_calls": 0, "steps": [
        {"id": "make", "title": "Create", "command": "lamb kb create Birds"},
        {"id": "use", "title": "Use", "command": f"lamb {command} --rag-collections @make.id --system-prompt 'Be kind.'"}]}
    card = render_details({"plan": plan, "names": names, "subjects": {str(assistant): "tutor"}}, "en", False)
    # Names for the assistant, the document and the earlier step, and nothing hidden.
    for line in ("Assistant:** tutor", "Document it always has:** Birds", "Knowledge base:** The result of step 1", "System prompt:** Be kind"):
        assert line in card
    assert birds not in card
    gone = basic_values({"command": f"lamb library delete-item {lib} {birds}",
                         "names": asyncio.run(shell.resource_names("library.delete-item", [lib, birds]))}, "en")
    assert "Assistants that stop answering:** tutor" in gone
    run(f"assistant update {assistant} --no-fixed-document")
    assert saved() is None
    assert "None from now on" in basic_values({"command": f"lamb assistant update {assistant} --no-fixed-document"}, "en")
    assert not asyncio.run(shell.execute(f"lamb assistant update {assistant} --fixed-document {birds} --no-fixed-document")).success


def test_ollama_would_cut_a_document_that_does_not_fit(school, model):  # noqa: F811
    school["db"].update_organization_config(school["orgs"]["home"], {"setups": {"default": {"providers": {
        "ollama": {"enabled": True, "base_url": "http://model.invalid", "models": ["small", "large"],
                   "context_windows": {"large": 32000}}}}}})
    _, (long,) = library(school, "member", "# Long\n\n" + "word " * 8000)
    small, large = (tutor(school, long, connector="ollama", llm=name) for name in ("small", "large"))
    answer, sent = model(small, "Why?")
    assert sent is None and "too long for its model" in json.loads(answer.body)["error"]["message"]
    assert "word word" in model(large, "Why?")[1][0]["content"]
    # The question counts too. Earlier turns do not: Ollama leaves them out.
    assert model(large, "Why?", "x" * 100_000, "Sure?")[1]
    answer, sent = model(large, "Why? " * 20_000)
    assert sent is None and "with the instructions and this question" in json.loads(answer.body)["error"]["message"]


def test_legatus_reads_it_only_from_a_library_the_user_can_open(school):  # noqa: F811
    from lamb.aac import document_sources
    from lamb.auth_context import _build_auth_context

    _, (rules,) = library(school, "member", RULES)
    assistant = tutor(school, rules)

    def read(who):
        auth = _build_auth_context(school["people"][who][1]["Authorization"].split()[1])
        return asyncio.run(document_sources.list_sources(auth, "assistant", assistant))

    assert [(row["kind"], row["item_id"], row["title"]) for row in read("member")] == [("library", rules, "Rules")]
    with pytest.raises((PermissionError, HTTPException)):
        read("colleague")


def test_the_assistant_can_cite_the_page(school, model):  # noqa: F811
    lib, (guide, rules) = library(school, "member", "# Guide\n\nTake the sample. Wash the box.", RULES)
    pages = settings.CONTENT_DIR / str(school["orgs"]["home"]) / lib / guide / "content" / "pages"
    pages.mkdir()
    # An empty page keeps its number, and page 10 comes after page 9.
    for number, text in {10: "Wash the box.", 9: "Take the sample. ![pH](../images/img_001.png)", 11: ""}.items():
        (pages / f"page_{number:03d}.md").write_text(text)
    document = fixed_document.look(guide, school["people"]["member"][0]["id"])
    assert [picture["source"] for picture in document.figures] == ["Guide, p. 9"]
    system = model(tutor(school, guide), "And the box?")[1][0]["content"]
    assert "[Page 9]\nTake the sample. [Figure: pH]\n\n[Page 10]\nWash the box.\n\n[Page 11]" in system
    # A text without pages gets no invented number.
    assert "[Page" not in model(tutor(school, rules), "When?")[1][0]["content"]
    # Page numbers are not text.
    for page in pages.iterdir():
        page.write_text("")
    assert fixed_document.look(guide, school["people"]["member"][0]["id"]).problem == "empty"
