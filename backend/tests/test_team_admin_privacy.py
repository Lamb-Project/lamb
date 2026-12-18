"""Only membership, explicit sharing or course access can open Team work, never an admin role."""
from uuid import uuid4

import pytest

from lamb import access_keys, teacher_access
from lamb.auth_context import _build_auth_context
from lamb.teams import service
from tests import test_admin_keys as keys
from tests import test_team_workspace as work

place = keys.place
ADMIN = "/creator/admin"
ORG = ADMIN + "/org-admin"
ASSISTANTS = "/creator/assistant"
SHARES = "/creator/lamb/assistant-sharing/shares"


@pytest.fixture
def lesson(place):
    team, owner, member = work.pair(place)
    aid = work.create(place, member)
    return team, owner, member, aid


def context(place, who):
    return _build_auth_context(place["people"][who][1]["Authorization"].split()[1])


@pytest.mark.parametrize("admin", ["orgadmin", "system"])
def test_administration_does_not_list_team_assistants_or_backing_profiles(place, lesson, admin):
    team, owner, member, aid = lesson
    client, headers = place["client"], place["people"][admin][1]
    email = place["db"].get_creator_user_by_id(team)["user_email"]
    scopes = [{"org": place["slug"]}]
    if admin == "system":
        scopes.append({"all_organizations": True})
    for scope in scopes:
        response = client.get(ORG + "/assistants", params=scope, headers=headers)
        assert response.status_code == 200
        listed = {a["id"] for a in response.json()["assistants"]}
        assert place["assistants"]["published"] in listed and aid not in listed
    for scope in ({"organization_id": place["orgs"]["home"]}, {"owner": email}):
        response = client.get(ASSISTANTS + "/get_assistants", params=scope, headers=headers)
        assert response.status_code == 200
        assert aid not in {a["id"] for a in response.json()["assistants"]}
        if "owner" in scope:
            assert response.json()["total_count"] == 0
    assert client.get(f"{ADMIN}/users/{team}/profile", headers=headers).status_code == 404
    assert client.get(f"{ORG}/assistants/{aid}/access", headers=headers,
                      params={"org": place["slug"]}).status_code == 404
    for personal in (owner, member):
        page = client.get(ASSISTANTS + "/get_assistants", headers=personal).json()
        assert [row["id"] for row in page["assistants"]] == [aid]


@pytest.mark.parametrize("admin", ["orgadmin", "system"])
def test_no_implicit_access_to_team_work_or_sharing(place, lesson, admin):
    _, owner, member, aid = lesson
    client, headers = place["client"], place["people"][admin][1]
    auth = context(place, admin)
    assert auth.can_access_assistant(aid) == "none"
    assert not auth.can_modify_assistant(aid)
    assert not auth.can_delete_assistant(aid)
    assert teacher_access.level(auth, aid) == "none"
    for path in (f"{ASSISTANTS}/get_assistant/{aid}", f"{ASSISTANTS}/{aid}/info",
                 f"{ASSISTANTS}/{aid}/usage", f"{SHARES}/{aid}"):
        assert client.get(path, headers=headers).status_code in (403, 404), path
    grant = {"user_emails": [place["people"]["orgadmin"][0]["email"]]}
    assert client.put(f"{SHARES}/{aid}", headers=headers, json=grant).status_code in (403, 404)
    assert client.put(f"{ASSISTANTS}/publish/{aid}", headers=headers,
                      json={"publish_status": True}).status_code in (403, 404)
    assert client.delete(f"{ASSISTANTS}/delete_assistant/{aid}", headers=headers).status_code in (403, 404)
    for personal in (owner, member):
        assert client.get(f"{ASSISTANTS}/get_assistant/{aid}", headers=personal).status_code == 200


@pytest.mark.parametrize("admin", ["orgadmin", "system"])
def test_private_team_storage_does_not_gain_an_administrator_owner(place, lesson, admin):
    team = lesson[0]
    db, home = place["db"], place["orgs"]["home"]
    kb_id, library_id = uuid4().hex, uuid4().hex
    assert db.register_kb(kb_id, "Notes", team, home, is_shared=False)
    assert db.create_library(library_id, "Files " + library_id, team, home)
    auth = context(place, admin)
    assert auth.can_access_kb(kb_id) == "none"
    assert auth.can_access_library(library_id) == "none"
    assert db.user_can_access_kb(kb_id, team) == (True, "owner")
    assert db.user_can_access_library(library_id, team) == (True, "owner")


def test_a_deliberate_share_to_an_admin_remains_a_revocable_read_only_share(place, lesson):
    team, owner, _, aid = lesson
    client = place["client"]
    admin, hdr = place["people"]["orgadmin"]
    sharing = f"{SHARES}/{aid}"
    target = {"user_emails": [admin["email"]]}
    assert client.put(sharing, headers=owner, json=target).status_code == 200
    user = context(place, "orgadmin")
    assert user.can_access_assistant(aid) == "shared"
    assert not user.can_modify_assistant(aid)
    assert client.get(f"{ASSISTANTS}/get_assistant/{aid}", headers=hdr).json()["access_level"] == "shared"
    peek = client.get(f"{ADMIN}/users/{admin['id']}/profile", headers=place["people"]["system"][1])
    assert peek.status_code == 200
    assert aid not in {a["id"] for a in peek.json()["shared_with_me"]["assistants"]["items"]}
    assert client.put(sharing, headers=owner, json={"user_emails": []}).status_code == 200
    assert user.can_access_assistant(aid) == "none"


@pytest.mark.parametrize("admin", ["orgadmin", "system"])
def test_publication_for_learners_does_not_grant_an_administrative_application_key(place, lesson, admin):
    _, owner, _, aid = lesson
    client, db = place["client"], place["db"]
    actor, headers = place["people"][admin]
    assert client.put(f"{ASSISTANTS}/publish/{aid}", headers=owner, json={"publish_status": True}).status_code == 200
    org = place["orgs"]["home"]
    assert aid not in {a["id"] for a in access_keys.organization_published(db, org)}
    assert keys.issue(place, admin, [aid], query="?org=" + place["slug"]).status_code == 400
    ordinary = place["assistants"]["published"]
    row, secret = access_keys.issue(db, origin="org_admin" if admin == "orgadmin" else "system_admin",
        organization_id=org, owner_user_id=actor["id"], assistant_ids=[aid, ordinary],
        label="Existing application", expires_at=service.now() + 300)
    # A legacy grant must be checked again at use time without changing unrelated grants.
    key = access_keys.from_bearer(db, secret)
    assert access_keys.assistant_ids(db, key) == {ordinary}
    listed = client.get(ORG + "/keys", params={"org": place["slug"]}, headers=headers).json()["keys"]
    assert next(item for item in listed if item["id"] == row["id"])["assistant_ids"] == [ordinary]


@pytest.mark.parametrize("empty", [True, False])
def test_no_team_usage_preserves_the_cost_response(place, monkeypatch, empty):
    from creator_interface import organization_router

    if empty:
        monkeypatch.setattr(organization_router.db_manager, "get_all_assistants_with_usage", lambda: [])
    else:
        # Even with an assistant, a Team without usage contributes no visible cost data.
        _, _, visiting = work.pair(place)
        work.create(place, visiting)
    headers = place["people"]["system"][1]
    result = place["client"].get(ADMIN + "/cost-overview", headers=headers)
    assert result.status_code == 200
    data = result.json()
    assert set(data) == {"assistants", "count"}
    assert data["count"] == len(data["assistants"])
    if empty:
        assert data["count"] == 0
    else:
        assert place["assistants"]["published"] in {row["id"] for row in data["assistants"]}


def test_school_costs_include_team_usage_without_assistant_rows(place, lesson):
    _, _, _, aid = lesson
    client, db = place["client"], place["db"]
    headers = place["people"]["system"][1]
    with service.connection(db, write=True) as (c, p):
        c.execute(f"INSERT INTO {p}assistant_usage_totals VALUES (?,11,3,14,0.12,?)", (aid, service.now()))
    result = client.get(ADMIN + "/cost-overview", headers=headers)
    assert result.status_code == 200
    data = result.json()
    assert data["team_totals"] == {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14, "cost_usd": 0.12}
    rows = {r["id"] for r in data["assistants"]}
    assert aid not in rows and place["assistants"]["published"] in rows
    assert client.put(f"{ADMIN}/assistant/{aid}/quota", headers=headers, json={"enabled": True}).status_code == 404
