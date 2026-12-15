"""Teachers' API keys through the Creator routes (#519; access design of 13 December 2026).

Until December 2026 a key opened every published assistant of its owner, and the system token
every assistant of every organization. A key now names its assistants: the ones the teacher
picks, or what the teacher may use when the key is made. The resolution of keys, what they
open and the call record are tested in test_access_keys.py.
"""
import uuid

import pytest
from fastapi.testclient import TestClient

from lamb import access_keys
from lamb import auth as lamb_auth
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant


@pytest.fixture(scope="module")
def place():
    import main
    db = LambDatabaseManager()
    tag = uuid.uuid4().hex[:8]
    org = db.create_organization(f"api-keys-{tag}", "API keys", config={"features": {"api_access": True}})
    users = {}
    for name in ("owner", "other"):
        email = f"{name}-{tag}@example.invalid"
        db.create_creator_user(user_email=email, user_name=name, password="a-password-0123456789", organization_id=org)
        user = db.get_creator_user_by_email(email)
        users[name] = (user, {"Authorization": "Bearer " + lamb_auth.create_token(
            {"sub": str(user["id"]), "email": email, "role": "user"})})
    owner = users["owner"][0]
    made = []
    for name, publish in (("one", True), ("two", True), ("draft", False)):
        aid = db.add_assistant(Assistant(name=f"{name}-{tag}", organization_id=org, owner=owner["email"],
                                         api_callback="{}", description="", system_prompt="", prompt_template="{user_input}",
                                         pre_retrieval_endpoint="", post_retrieval_endpoint="", RAG_endpoint="",
                                         RAG_Top_k=0, RAG_collections=""))
        if publish:
            db.publish_assistant(aid, name, owner["email"], f"g-{aid}", name, f"keys-{tag}-{aid}")
        made.append(aid)
    return {"db": db, "client": TestClient(main.app, raise_server_exceptions=False), "users": users,
            "one": made[0], "two": made[1], "draft": made[2]}


def test_a_key_made_without_a_choice_names_what_the_teacher_may_use(place):
    made = place["client"].post("/creator/api-keys", headers=place["users"]["owner"][1], json={"label": "app"})
    assert made.status_code == 201, made.text
    body = made.json()
    assert body["api_key"].startswith("lamb_ak_") and sorted(body["assistant_ids"]) == sorted([place["one"], place["two"]])
    key = access_keys.from_bearer(place["db"], body["api_key"])
    assert access_keys.assistant_ids(place["db"], key) == {place["one"], place["two"]}


def test_a_key_can_name_one_assistant(place):
    made = place["client"].post("/creator/api-keys", headers=place["users"]["owner"][1],
                                json={"label": "one only", "assistant_ids": [place["one"]]})
    assert made.status_code == 201 and made.json()["assistant_ids"] == [place["one"]]
    key = access_keys.from_bearer(place["db"], made.json()["api_key"])
    assert access_keys.assistant_ids(place["db"], key) == {place["one"]}


def test_a_key_cannot_name_an_assistant_the_teacher_may_not_use(place):
    for named in ([place["draft"]], [place["one"], 999999]):
        refused = place["client"].post("/creator/api-keys", headers=place["users"]["owner"][1], json={"assistant_ids": named})
        assert refused.status_code == 400, named
    assert place["client"].post("/creator/api-keys", headers=place["users"]["other"][1], json={}).status_code == 400


def test_the_list_shows_metadata_and_assistants_never_the_key(place):
    made = place["client"].post("/creator/api-keys", headers=place["users"]["owner"][1], json={"assistant_ids": [place["two"]]}).json()
    listed = place["client"].get("/creator/api-keys", headers=place["users"]["owner"][1])
    assert listed.status_code == 200
    entry = next(k for k in listed.json() if k["id"] == made["id"])
    assert entry["assistant_ids"] == [place["two"]] and entry["status"] == "active"
    assert made["api_key"] not in listed.text
    assert all(k["id"] != made["id"] for k in place["client"].get("/creator/api-keys", headers=place["users"]["other"][1]).json())


def test_only_its_owner_revokes_a_key(place):
    made = place["client"].post("/creator/api-keys", headers=place["users"]["owner"][1], json={}).json()
    assert place["client"].delete(f"/creator/api-keys/{made['id']}", headers=place["users"]["other"][1]).status_code == 404
    assert access_keys.from_bearer(place["db"], made["api_key"]) is not None
    assert place["client"].delete(f"/creator/api-keys/{made['id']}", headers=place["users"]["owner"][1]).status_code == 204
    assert access_keys.from_bearer(place["db"], made["api_key"]) is None


def test_no_key_without_api_access_for_the_organization(place):
    db = place["db"]
    org = db.get_organization_by_id(place["users"]["owner"][0]["organization_id"])
    db.update_organization_config(org["id"], {**org["config"], "features": {"api_access": False}})
    try:
        assert place["client"].post("/creator/api-keys", headers=place["users"]["owner"][1], json={}).status_code == 403
    finally:
        db.update_organization_config(org["id"], {**org["config"], "features": {"api_access": True}})


def test_the_page_lists_the_assistants_a_new_key_may_open(place):
    listed = place["client"].get("/creator/api-keys/assistants", headers=place["users"]["owner"][1])
    assert listed.status_code == 200, listed.text
    assert sorted(a["id"] for a in listed.json()) == sorted([place["one"], place["two"]])
    assert all(a["name"] for a in listed.json())
    assert place["client"].get("/creator/api-keys/assistants", headers=place["users"]["other"][1]).json() == []
