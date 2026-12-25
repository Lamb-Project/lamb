"""Keys that administrators issue for applications.

An organization administrator, or the system administrator acting on an organization, issues a
key that names some of that organization's published assistants and always expires; no key
opens everything. The secret is shown once. The key stops when its owner stops being an
administrator of that organization, and it can be revoked.
"""
import uuid
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

import config
from lamb import access_keys
from lamb import auth as lamb_auth
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant

ROUTE = "/creator/admin/org-admin/keys"


def assistant(db, org, owner, name, publish):
    aid = db.add_assistant(Assistant(name=name, organization_id=org, owner=owner, api_callback="{}", description="",
                                     system_prompt="", prompt_template="{user_input}", pre_retrieval_endpoint="",
                                     post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=0, RAG_collections=""))
    if publish:
        db.publish_assistant(aid, name, owner, f"g-{aid}", name, f"admin-keys-{aid}-{uuid.uuid4().hex[:6]}")
    return aid


@pytest.fixture(scope="module")
def place():
    import main
    db = LambDatabaseManager()
    tag = uuid.uuid4().hex[:8]
    orgs, people = {}, {}
    for name in ("home", "other"):
        orgs[name] = db.create_organization(f"admin-keys-{name}-{tag}", name.title(), config={"features": {}})
    for name, org, role in (("orgadmin", "home", "admin"), ("member", "home", "member"),
                            ("colleague", "home", "member"), ("stranger", "other", "admin")):
        email = f"{name}-{tag}@example.invalid"
        db.create_creator_user(user_email=email, user_name=name, password="a-password-0123456789", organization_id=orgs[org])
        user = db.get_creator_user_by_email(email)
        db.assign_organization_role(orgs[org], user["id"], role)
        people[name] = (user, {"Authorization": "Bearer " + lamb_auth.create_token(
            {"sub": str(user["id"]), "email": email, "role": "user"})})
    admin = db.get_creator_user_by_email(config.LAMB_ADMIN_EMAIL)
    people["system"] = (admin, {"Authorization": "Bearer " + lamb_auth.create_token(
        {"sub": str(admin["id"]), "email": admin["email"], "role": "admin"})})
    owner = people["member"][0]["user_email"] if "user_email" in people["member"][0] else people["member"][0]["email"]
    made = {"published": assistant(db, orgs["home"], owner, f"Published {tag}", True),
            "draft": assistant(db, orgs["home"], owner, f"Draft {tag}", False),
            "elsewhere": assistant(db, orgs["other"], people["stranger"][0]["email"], f"Elsewhere {tag}", True)}
    return {"db": db, "client": TestClient(main.app, raise_server_exceptions=False), "orgs": orgs, "people": people,
            "assistants": made, "slug": f"admin-keys-home-{tag}"}


def issue(place, who, assistants, days=30, query=""):
    return place["client"].post(ROUTE + query, headers=place["people"][who][1],
                                json={"label": "grading app", "assistant_ids": assistants, "expires_in_days": days})


def test_the_organization_admin_sees_what_a_key_may_open(place):
    listed = place["client"].get(ROUTE, headers=place["people"]["orgadmin"][1])
    assert listed.status_code == 200, listed.text
    assert [a["id"] for a in listed.json()["assistants"]] == [place["assistants"]["published"]]
    assert listed.json()["keys"] == []
    assert place["client"].get(ROUTE, headers=place["people"]["member"][1]).status_code == 403


def test_a_key_names_published_assistants_of_the_organization_and_expires(place):
    made = issue(place, "orgadmin", [place["assistants"]["published"]])
    assert made.status_code == 201, made.text
    body = made.json()
    assert body["origin"] == "org_admin" and body["api_key"].startswith("lamb_ak_") and body["expires_at"]
    key = access_keys.from_bearer(place["db"], body["api_key"])
    assert key and access_keys.assistant_ids(place["db"], key) == {place["assistants"]["published"]}
    listed = place["client"].get(ROUTE, headers=place["people"]["orgadmin"][1]).json()["keys"]
    assert [k["id"] for k in listed] == [body["id"]] and "api_key" not in listed[0]
    assert body["api_key"] not in str(listed)


@pytest.mark.parametrize("which, days, status", [
    ("draft", 30, 400), ("elsewhere", 30, 400), (None, 30, 422), ("published", 0, 422), ("published", 366, 422)])
def test_what_an_administrators_key_cannot_be(place, which, days, status):
    named = [place["assistants"][which]] if which else []
    assert issue(place, "orgadmin", named, days).status_code == status


def test_a_key_stops_when_revoked_or_when_its_owner_is_no_longer_an_administrator(place):
    db = place["db"]
    first = issue(place, "orgadmin", [place["assistants"]["published"]]).json()
    stranger = place["client"].delete(f"{ROUTE}/{first['id']}", headers=place["people"]["stranger"][1])
    assert stranger.status_code == 404                                         # another organization's key
    assert place["client"].delete(f"{ROUTE}/{first['id']}", headers=place["people"]["orgadmin"][1]).status_code == 204
    assert access_keys.from_bearer(db, first["api_key"]) is None
    assert place["client"].delete(f"{ROUTE}/{first['id']}", headers=place["people"]["orgadmin"][1]).status_code == 404
    second = issue(place, "orgadmin", [place["assistants"]["published"]]).json()
    assert access_keys.from_bearer(db, second["api_key"]) is not None
    user = place["people"]["orgadmin"][0]
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {db.table_prefix}organization_roles SET role='member' WHERE user_id=? AND organization_id=?",
                  (user["id"], place["orgs"]["home"]))
    try:
        assert access_keys.from_bearer(db, second["api_key"]) is None
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {db.table_prefix}organization_roles SET role='admin' WHERE user_id=? AND organization_id=?",
                      (user["id"], place["orgs"]["home"]))


def test_the_system_administrator_issues_for_an_organization(place):
    made = issue(place, "system", [place["assistants"]["published"]], query=f"?org={place['slug']}")
    assert made.status_code == 201, made.text
    assert made.json()["origin"] == "system_admin"
    key = access_keys.from_bearer(place["db"], made.json()["api_key"])
    assert key and key.organization_id == place["orgs"]["home"]
