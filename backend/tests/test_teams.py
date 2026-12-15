"""An invitation grants only the named Team, never the owner's account or the organization."""
import json
import sqlite3

from fastapi import HTTPException
import pytest

from lamb import auth
from lamb.teams import service as teams
from tests.test_admin_keys import place


def call(place, path="", who="member", method="GET", body=None, admin=False):
    base = "/creator/admin/org-admin/settings/teams" if admin else "/creator/teams"
    return place["client"].request(method, base + path, headers=place["people"][who][1], json=body)


def enable(place, value=True):
    result = call(place, who="orgadmin", method="PUT", body={"enabled": value}, admin=True)
    assert result.status_code == 200 and result.json()["enabled"] is value, result.text


def make(place, name="Calculus", who="member"):
    enable(place)
    created = call(place, who=who, method="POST", body={"name": name})
    assert created.status_code == 201, created.text
    return created.json()


def invite(place, team):
    result = call(place, f"/{team}/invitation", method="POST")
    assert result.status_code == 201 and "no-store" in result.headers["cache-control"]
    return result.json()["code"]


def join(place, code, who="stranger"):
    return call(place, "/join", who, "POST", {"code": code})


def test_feature_only_controls_creation_and_belongs_to_the_host(place):
    enable(place, False)
    assert call(place).json()["can_create"] is False
    assert call(place, method="POST", body={"name": "Calculus"}).status_code == 403
    assert call(place, admin=True, method="PUT", body={"enabled": True}).status_code == 403
    assert call(place, "?org=" + place["slug"], "stranger", "PUT", {"enabled": True}, admin=True).status_code == 404
    assert call(place, "?org=" + place["slug"], "system", "PUT", {"enabled": True}, admin=True).status_code == 200
    assert call(place, who="orgadmin", admin=True).json()["enabled"]
    assert call(place, who="stranger").json()["can_create"] is False
    item = make(place, " Geometry ")
    assert item["role"] == "owner" and item["name"] == "Geometry"
    assert item["organization_id"] == place["orgs"]["home"]
    assert call(place, method="POST", body={"name": "Fake", "organization_id": 12}).status_code == 422
    assert call(place, method="POST", body={"name": "  "}).status_code == 422
    enable(place, False)
    assert item in call(place).json()["teams"]


def test_owner_has_no_credentials_and_cannot_be_taken_over(place):
    item = make(place)
    db, tid = place["db"], item["team_id"]
    with teams.connection(db) as (c, p):
        account = c.execute(f"SELECT * FROM {p}Creator_users WHERE id=?", (tid,)).fetchone()
        assert account["organization_id"] == place["orgs"]["home"] and account["auth_provider"] == "team"
        assert not account["enabled"] and not account["password_hash"] and not account["lti_user_id"]
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(f"UPDATE {p}Creator_users SET enabled=1 WHERE id=?", (tid,))
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(f"UPDATE {p}Creator_users SET password_hash='anything' WHERE id=?", (tid,))
    token = auth.create_token({"sub": str(tid), "role": "user", "email": account["user_email"]})
    response = place["client"].get("/creator/teams", headers={"Authorization": "Bearer " + token})
    assert response.status_code == 401


def test_cross_organization_creator_cannot_manage_or_claim_others(place):
    first, other = make(place), make(place, "Chemistry")
    team = first["team_id"]
    code = invite(place, team)
    assert join(place, "not a code").status_code == 400
    assert call(place, "/join", "stranger", "POST", {"code": code, "role": "owner"}).status_code == 422
    joined = join(place, code.lower()).json()
    assert joined["organization_id"] == place["orgs"]["home"] and joined["role"] == "member"
    assert join(place, code).json() == joined
    assert join(place, code, "member").json() == first
    visible = call(place, who="stranger").json()
    assert joined in visible["teams"] and not visible["can_create"]
    assert other["team_id"] not in [t["team_id"] for t in visible["teams"]]
    for path, method in [("", "GET"), ("/invitation", "POST"), ("/invitation", "DELETE"),
                         ("/members/" + str(first["member_id"]), "DELETE"), ("/history", "GET")]:
        assert call(place, f"/{team}" + path, "stranger", method).status_code == 403
    assert call(place, f"/{team}", "orgadmin").status_code == 404
    members = call(place, f"/{team}").json()
    assert len(members["members"]) == 2 and code not in json.dumps(members)
    assert "actor_key" not in json.dumps(members)
    assert call(place, f"/{team}/members/{first['member_id']}", method="DELETE").status_code == 409
    assert call(place, f"/{other['team_id']}/members/{joined['member_id']}", method="DELETE").status_code == 404
    events = call(place, f"/{team}/history").json()
    assert [r["event"] for r in events] == ["joined", "invitation_created", "created"]
    assert events[0]["member_id"] == joined["member_id"] and code not in json.dumps(events)


def test_removal_preserves_other_members_and_requires_a_new_invitation(place):
    team = make(place)["team_id"]
    first = invite(place, team)
    person = join(place, first).json()
    second = invite(place, team)
    assert join(place, first, "orgadmin").status_code == 400
    removed = call(place, f"/{team}/members/{person['member_id']}", method="DELETE")
    assert removed.status_code == 204
    assert person not in call(place, who="stranger").json()["teams"]
    assert join(place, second).status_code == 400
    assert join(place, second, "orgadmin").status_code == 200
    assert call(place, f"/{team}/invitation", method="DELETE").status_code == 204
    assert join(place, second, "member").status_code == 400
    assert join(place, invite(place, team)).json()["member_id"] == person["member_id"]
    assert len(call(place, f"/{team}").json()["members"]) == 3


def test_lms_membership_not_derived_from_name_or_lms_user_id_alone(place):
    team = make(place)["team_id"]
    code = invite(place, team)
    db = place["db"]
    teacher = teams.lms_actor("school.example", "42", "Ana")
    other = teams.lms_actor("second.example", "42", "Ana")
    student = teams.lms_actor("school.example", "42", "Ana", activity_id=17)
    assert not teams.mine(db, teacher)["can_create"]
    with pytest.raises(HTTPException):
        teams.create(db, teacher, "Unexpected")
    assert teams.join(db, teacher, code)["team_id"] == team
    assert teams.mine(db, teacher)["teams"][0]["role"] == "member"
    for actor in (student, other):
        assert not teams.mine(db, actor)["teams"]
    with pytest.raises(HTTPException):
        teams.join(db, student, code)
    with teams.connection(db) as (c, p):
        row = c.execute(f"SELECT * FROM {p}team_invites WHERE team_id=?", (team,)).fetchone()
        assert row["code_digest"] == teams.digest(code) and code not in str(dict(row))
        assert not c.execute(f"SELECT 1 FROM {p}Creator_users WHERE user_name='Ana' AND organization_id=?",
                             (place["orgs"]["home"],)).fetchone()


def test_internal_owner_is_absent_from_account_management_but_available_for_sharing(place):
    team = make(place, "Methods")["team_id"]
    db, org = place["db"], place["orgs"]["home"]
    assert team not in {row["id"] for row in db.get_organization_users(org)}
    assert team not in {row["id"] for row in db.get_creator_users()}
    res = place["client"].get("/creator/admin/users/list", params={"search": "lamb-team.invalid"},
                              headers=place["people"]["system"][1])
    assert res.status_code == 200 and res.json()["pagination"]["total"] == 0
    assert any(row["id"] == team and row["name"].endswith("Methods") for row in db.get_users_in_organization(org))


def test_unshared_team_work_stays_out_of_the_host_organization_chat(place):
    from tests.test_admin_keys import assistant

    db, org = place["db"], place["orgs"]["home"]
    team = make(place, "Teacher exercise")["team_id"]
    account = db.get_creator_user_by_id(team)
    aid = assistant(db, org, account["user_email"], "Private exercise", False)
    response = place["client"].post(f"/creator/assistant/{aid}/chat/completions",
        json={"messages": [{"role": "user", "content": "Question"}]}, headers=place["people"]["member"][1])
    assert response.status_code == 403
