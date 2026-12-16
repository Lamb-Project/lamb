"""The system prompt and its page receipt are one conversation-start decision."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from lamb import notepads
from lamb.completions import prompt_filters as filters
from lamb.completions.conversation_state import Conversation, PromptContext
from tests.test_admin_keys import place
from tests.test_notepads import call, make, FIRST, SECOND
from tests.test_prompt_filters import assistant, config, database, execute

DRAW = "Solve {{PAGE:exercises:{{RANDOM:1-2}}}}"
KEY = "b" * 32
OWNER = "editor@example.invalid"


def metadata(uid=KEY, draw=True):
    data = config()
    items = data["prompt_filters"]["items"]
    page = {**items[0], "type": "page", "id": "ex", "options": {"notepads": {"exercises": uid}}}
    if not draw:
        items.clear()
    items.append(page)
    return data


def prepare(path, student):
    prefix, context = database(path, student)
    with sqlite3.connect(path) as c:
        c.execute("""CREATE TABLE T_Creator_users(id INTEGER PRIMARY KEY, user_email TEXT, user_name TEXT,
                     user_type TEXT, organization_id INTEGER)""")
        c.execute("INSERT INTO T_Creator_users VALUES(11,?,'Editor','creator',9)", (OWNER,))
        notepads.create_schema(c, prefix)
        c.execute("INSERT INTO T_notepads VALUES(?,11,9,'Exam',?,2,2,0,0)", (KEY, json.dumps([FIRST, SECOND])))
    return prefix, context, assistant(owner=OWNER, system_prompt=DRAW)


@pytest.mark.parametrize("student", [True, False])
def test_one_frozen_page_across_retries_edits_and_removal(tmp_path, student):
    path = tmp_path / "school.db"
    p, context, model = prepare(path, student)
    table = "T_conversation_prompts" if student else "T_prompt_filter_states"
    data = metadata()
    data["prompt_filters"]["assigned_pages"] = [{"title": "not a real assignment"}]
    with patch.object(filters.secrets, "randbelow", return_value=1) as draw:
        result = execute(path, p, context, model, data)
        assert result.system_prompt == "Solve " + SECOND["text"]
        assert result.prompt_template == model.prompt_template
        with sqlite3.connect(path) as c:
            definition = json.loads(c.execute(f"SELECT definition FROM {table}").fetchone()[0])
            assert definition["assigned_pages"] == [
                {"alias": "exercises", "number": 2, "title": SECOND["title"], "revision": 2}]
            assert SECOND["text"] not in json.dumps(definition)
            c.execute("UPDATE T_notepads SET pages='[]', page_count=0, revision=3")
        assert execute(path, p, context, model, data).system_prompt == result.system_prompt
        with sqlite3.connect(path) as c:
            c.execute("DELETE FROM T_notepads")
        assert execute(path, p, context, model, data).system_prompt == result.system_prompt
        draw.assert_called_once_with(2)


def test_second_conversation_gets_an_independent_draw(tmp_path):
    path = tmp_path / "school.db"
    p, context, model = prepare(path, True)
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO T_conversations(id,key_id,assistant_id,chat,created_at,updated_at) VALUES('b',7,5,'{}',0,0)")
    with patch.object(filters.secrets, "randbelow", side_effect=[1, 0]) as draw:
        assert execute(path, p, context, model, metadata()).system_prompt == "Solve " + SECOND["text"]
        assert execute(path, p, Conversation("core", "b", "7"), model, metadata()).system_prompt == "Solve " + FIRST["text"]
        assert draw.call_count == 2


def test_concurrent_first_turns_cannot_redraw(tmp_path):
    path = tmp_path / "school.db"
    p, context, model = prepare(path, True)
    barrier = Barrier(6)

    def start(_):
        barrier.wait()
        return execute(path, p, context, model, metadata()).system_prompt

    with patch.object(filters.secrets, "randbelow", return_value=1) as draw, ThreadPoolExecutor(6) as pool:
        assert set(pool.map(start, range(6))) == {"Solve " + SECOND["text"]}
        draw.assert_called_once()


@pytest.mark.parametrize("marker", ["{{PAGE:exercises:0}}", "{{PAGE:wrong:1}}", "{{PAGE:exercises:}}",
                                     "{{PAGE:exercises:3}", "{{PAGE:exercises:{{RANDOM:1-2}}}}"])
def test_malformed_markers_or_missing_random_filter(marker):
    with pytest.raises(ValueError):
        filters.validate_definition(metadata(draw=False), marker)


def test_page_is_last_and_only_once():
    m = metadata()
    items = m["prompt_filters"]["items"]
    for extra in items.copy():
        items.append({**extra, "id": "duplicate"})
        with pytest.raises(ValueError, match="last"):
            filters.validate_definition(m, DRAW)
        items.pop()
    items.reverse()
    with pytest.raises(ValueError, match="Random"):
        filters.validate_definition(m, DRAW)


@pytest.mark.parametrize("text", ["{{PAGE:exercises:3}}", "{{PAGE:exercises:missing}}",
                                  "{{PAGE:exercises:{{RANDOM:1-3}}}}", "{{PAGE:exercises:{{RANDOM:0-2}}}}",
                                  "a" * 99_974 + "{{PAGE:exercises:1}}"],
                         ids=["number", "title", "range", "zero", "size"])
def test_invalid_scenario_does_not_draw_or_persist(tmp_path, text):
    path = tmp_path / "school.db"
    p, context, model = prepare(path, True)
    with patch.object(filters.secrets, "randbelow") as draw, pytest.raises(HTTPException) as error:
        execute(path, p, context, assistant(owner=OWNER, system_prompt=text), metadata())
    assert error.value.status_code == 400
    draw.assert_not_called()
    with sqlite3.connect(path) as c:
        assert not c.execute("SELECT * FROM T_conversation_prompts").fetchall()


def preview(place, text, data, who="member", validate=False):
    return place["client"].post("/creator/assistant/prompt-filters/preview",
        headers=place["people"][who][1], json={"system_prompt": text, "metadata": data, "validate_only": validate})


def test_preview_is_scoped_and_inserts_each_page_literally_once(place):
    text = "Keep {{RANDOM:20-50}} and {{PAGE:exercises:2}} literal."
    doc = make(place, pages=[{**FIRST, "text": text}, SECOND])
    data = metadata(doc["id"])
    prompt = "{{PAGE:exercises:1}} / {{PAGE:exercises:HEAT: BALANCE}}"
    got = preview(place, prompt, data)
    assert got.status_code == 200 and got.json()["system_prompt"] == text + " / " + SECOND["text"], got.text
    assert [a["number"] for a in got.json()["assigned_pages"]] == [1, 2]
    with patch.object(filters.secrets, "randbelow") as draw:
        assert preview(place, DRAW, data, validate=True).json() == {"valid": True}
        draw.assert_not_called()
    assert preview(place, DRAW, data, who="orgadmin").status_code == 404
    assert preview(place, DRAW, data, who="stranger", validate=True).status_code == 404
    path = "/" + doc["id"] + "/sharing"
    assert call(place, path, "PUT", {"revision": 1, "is_shared": True}).status_code == 200
    assert preview(place, DRAW, data, who="orgadmin").status_code == 200
    assert preview(place, DRAW, data, who="stranger").status_code == 404
    model = assistant(owner=place["people"]["orgadmin"][0]["email"], organization_id=place["orgs"]["home"],
                      system_prompt=prompt)
    ephemeral = PromptContext()
    assert ephemeral.prepare(model, data).system_prompt == got.json()["system_prompt"]
    assert call(place, path, "PUT", {"revision": 2, "is_shared": False}).status_code == 200
    assert PromptContext.from_payload(ephemeral.export()).prepare(model, data).system_prompt == got.json()["system_prompt"]
    with pytest.raises(HTTPException) as err:
        PromptContext().prepare(model, data)
    assert err.value.status_code == 404


def test_save_checks_ownership_without_drawing(place):
    doc = make(place)
    data = {**metadata(doc["id"]), "rag_processor": "no_rag", "connector": "bypass", "llm": "debug-bypass"}

    def create(who="member", **extra):
        return place["client"].post("/creator/assistant/create_assistant", headers=place["people"][who][1],
            json={"name": "Page-" + uuid4().hex[:8], "description": "Work", "system_prompt": DRAW,
                  "metadata": json.dumps(data), **extra})

    with patch.object(filters.secrets, "randbelow") as draw:
        assert create(who="stranger").status_code == 404
        assert create(prompt_template="{{PAGE:exercises:1}}").status_code == 400
        assert create(system_prompt="{{PAGE:exercises:7}}").status_code == 400
        result = create()
        assert result.status_code in (200, 201), result.text
        draw.assert_not_called()
    saved = place["db"].get_assistant_by_id(result.json()["assistant_id"])
    assert saved.system_prompt == DRAW
    assert json.loads(saved.api_callback)["prompt_filters"] == data["prompt_filters"]
