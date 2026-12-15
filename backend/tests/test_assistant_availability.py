"""An owner can pause a draft without losing the assistant or its conversations."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4
import json
import sqlite3

import pytest

from lamb import access_keys, assistant_availability
from lamb.lti_activity_manager import LtiActivityManager
from lamb.migrations import MigrationRunner
from tests.test_admin_keys import place, issue
from tests.test_publication_quotas import make, publish


def toggle(room, aid, value, who="member"):
    return room["client"].patch(f"/creator/assistant/{aid}/enabled", headers=room["people"][who][1],
                                json={"enabled": value})


def edit(room, aid, **body):
    return room["client"].put(f"/creator/assistant/update_assistant/{aid}",
                              headers=room["people"]["member"][1], json=body)


@pytest.mark.parametrize("p", ["", "school_"])
def test_migration_preserves_drafts_and_existing_assistants(p):
    runner = MigrationRunner(SimpleNamespace(table_prefix=p))
    with closing(sqlite3.connect(":memory:")) as c:
        c.execute(f"CREATE TABLE {p}assistants(id INTEGER PRIMARY KEY)")
        c.execute(f"INSERT INTO {p}assistants(id) VALUES (10)")
        for _ in range(2):
            runner._migration_50(c.cursor())
        c.execute(f"INSERT INTO {p}assistants(id) VALUES (11)")
        assert c.execute(f"SELECT enabled FROM {p}assistants").fetchall() == [(1,), (1,)]
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(f"UPDATE {p}assistants SET enabled=NULL")


@pytest.mark.parametrize("who", ["member", "orgadmin", "system"])
def test_draft_state_and_publication_are_mutually_consistent(place, who):
    db, aid = place["db"], make(place)
    assert db.get_assistant_by_id(aid).enabled is True
    response = toggle(place, aid, False, who)
    assert response.status_code == 200 and response.json()["enabled"] is False, response.text
    assert db.get_assistant_by_id(aid).enabled is False
    refused = publish(place, aid)
    assert refused.status_code == 400 and refused.json()["detail"]["code"] == "disabled_assistant_cannot_be_published"
    assert toggle(place, aid, True, who).status_code == 200
    assert not db.get_assistant_by_id_with_publication(aid)["published"]
    assert publish(place, aid).status_code == 200
    refused = toggle(place, aid, False, who)
    assert refused.status_code == 400 and refused.json()["detail"]["code"] == "published_assistant_cannot_be_disabled"
    assert toggle(place, aid, True, who).status_code == 200
    assert publish(place, aid, False).status_code == 200
    assert db.get_assistant_by_id(aid).enabled is True
    assert toggle(place, aid, False, who).status_code == 200


def test_invalid_input_and_scope(place):
    aid = make(place)
    for value in ("false", None, 0, [], {}):
        assert toggle(place, aid, value).status_code == 422
    assert toggle(place, aid, False, "stranger").status_code == 404
    assert toggle(place, 999999999, True).status_code == 404
    assert place["client"].patch(f"/creator/assistant/{aid}/enabled", json={"enabled": False}).status_code in (401, 403)
    assert place["db"].get_assistant_by_id(aid).enabled is True


def test_disabled_creation_partial_edit_and_published_full_edit(place):
    client, headers, db = place["client"], place["people"]["member"][1], place["db"]
    created = client.post("/creator/assistant/create_assistant", headers=headers, json={
        "name": "Pause-" + uuid4().hex[:8], "description": "Original", "enabled": False,
        "metadata": json.dumps({"prompt_processor": "simple_augment", "rag_processor": "no_rag",
                     "connector": "bypass", "llm": "debug-bypass"}),
    })
    assert created.status_code in (200, 201), created.text
    aid = created.json()["assistant_id"]
    assert created.json()["enabled"] is False
    assert db.get_assistant_by_id(aid).enabled is False
    assert client.get(f"/creator/assistant/get_assistant/{aid}", headers=headers).json()["enabled"] is False
    listed = client.get("/creator/assistant/get_assistants?limit=100", headers=headers).json()
    assert next(a for a in listed["assistants"] if a["id"] == aid)["enabled"] is False
    result = edit(place, aid, description="Reworked")
    assert result.status_code == 200, result.text
    assert db.get_assistant_by_id(aid).enabled is False
    assert edit(place, aid, enabled="true").status_code == 400
    assert edit(place, aid, enabled=True).status_code == 200
    assert publish(place, aid).status_code == 200
    refused = edit(place, aid, enabled=False, description="Should roll back")
    assert refused.status_code == 400 and refused.json()["detail"]["code"] == "published_assistant_cannot_be_disabled"
    assert db.get_assistant_by_id(aid).description == "Reworked"
    assert publish(place, aid, False).status_code == 200
    assert edit(place, aid, enabled=False).status_code == 200
    with pytest.raises(assistant_availability.InvalidAvailability):
        db.update_assistant_publication(aid, "group", "group", "reactivated")


def test_a_key_and_a_class_lose_access_while_creator_can_still_edit(place):
    db, aid, client = place["db"], make(place), place["client"]
    user, headers = place["people"]["member"]
    activity = LtiActivityManager().configure_activity("pause-" + uuid4().hex, user["organization_id"], [aid],
                                                       user["email"], activity_name="Pause")
    key = access_keys.for_activity(db, activity["id"])
    assert access_keys.opens(db, key, aid)
    assert publish(place, aid).status_code == 200
    api_key = issue(place, "orgadmin", [aid]).json()["api_key"]
    external = {"Authorization": "Bearer " + api_key}
    model = f"lamb_assistant.{aid}"
    body = {"messages": [{"role": "user", "content": "Question"}], "model": model}
    def names(path, auth):
        response = client.get(path, headers=auth)
        assert response.status_code == 200, response.text
        return {row["id"] for row in response.json()["data"]}
    assert model in names("/v1/models", external)
    assert publish(place, aid, False).status_code == 200
    assert toggle(place, aid, False).status_code == 200
    assert model not in names("/v1/models", external)
    assert model not in names("/creator/models", headers)
    for path in ("/v1/chat/completions", f"/lamb/v1/completions/?assistant={aid}", "/v1/conversations"):
        assert client.post(path, headers=external, json=body).status_code == 403
    assert client.post(f"/creator/assistant/{aid}/chat/completions", headers=headers, json=body).status_code == 403
    assert not access_keys.opens(db, key, aid)
    assert toggle(place, aid, True).status_code == 200
    assert access_keys.opens(db, key, aid)
    assert model in names("/creator/models", headers)
    assert publish(place, aid).status_code == 200
    assert model in names("/v1/models", external)


def test_publishing_and_disabling_concurrently_cannot_create_a_disabled_publication(place):
    db, aid = place["db"], make(place)
    draft = db.get_assistant_by_id(aid)
    barrier = Barrier(2, timeout=5)

    def try_change(action):
        barrier.wait()
        try:
            if action == "publish":
                return db.publish_assistant(aid, draft.name, draft.owner, "g", "g", draft.name)
            return assistant_availability.set_enabled(db, aid, False)
        except assistant_availability.InvalidAvailability:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(try_change, ["publish", "pause"])) == [False, True]
    state = db.get_assistant_by_id_with_publication(aid)
    assert state["published"] == state["enabled"]


def test_query_compatibility_and_ambiguous_toggle(place):
    aid = make(place)
    path, headers = f"/creator/assistant/{aid}/enabled", place["people"]["member"][1]
    result = place["client"].patch(path + "?enabled=false", headers=headers)
    assert result.status_code == 200 and result.json()["success"]
    assert result.json()["assistant"]["id"] == aid and not result.json()["assistant"]["enabled"]
    assert place["client"].patch(path, headers=headers).status_code == 422
    assert place["client"].patch(path + "?enabled=true", json={"enabled": False}, headers=headers).status_code == 422
    assert not place["db"].get_assistant_by_id(aid).enabled
