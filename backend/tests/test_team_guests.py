"""An instructor arriving without a Creator receives only their own guest membership."""
from uuid import uuid4
import json

from lamb import lti_onboarding as onboarding
from lamb.lti13.store import Store
from lamb.teams import service as teams
from tests.test_admin_keys import place
from tests.test_teams import call, invite, make
from tests.test_team_workspace import create


def ticket(subject, *, instance="campus", protocol="1.1", display_name="Ana", **kwargs):
    return onboarding.issue_ticket(lms_user_id=subject, lms_email="", display_name=display_name,
        resource_link_id="launch", protocol=protocol, lms_instance=instance, **kwargs)


def post(place, proof, **kwargs):
    return place["client"].post("/lamb/v1/lti/teams/guest", data={"ticket": proof, **kwargs})


def handoff(response):
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    assert "nonce-" in response.headers["content-security-policy"]
    assert "localStorage" not in response.text and "?token=" not in response.text
    data = json.JSONDecoder().raw_decode(response.text.split("JSON.stringify(", 1)[1])[0]
    assert data["personal"] is False and data["team"]["role"] == "member"
    return data, {"Authorization": "Bearer " + data["token"]}


def count_creators(db):
    with teams.connection(db) as (c, p):
        return c.execute(f"SELECT COUNT(*) FROM {p}Creator_users").fetchone()[0]


def test_guest_keeps_work_without_a_creator_account_and_returns_on_another_launch(place):
    team = make(place, "Methods")["team_id"]
    code = invite(place, team)
    db, client = place["db"], place["client"]
    count = count_creators(db)
    subject = uuid4().hex
    proof = ticket(subject, display_name="A <teacher>")
    assert post(place, proof, team_id=team).status_code == 403
    reply = post(place, proof, team_code=code, display_name="Someone else")
    assert "A <teacher>" not in reply.text and code not in reply.text
    profile, headers = handoff(reply)
    assert profile["team"]["display_name"] == "A <teacher>"
    assert profile["team"]["team_id"] == team
    assert profile["team"]["kind"] == "instructor"
    assert count_creators(db) == count
    aid = create(place, headers)
    assert client.get("/creator/teams", headers=headers).status_code == 403
    assert client.get("/creator/activities", headers=headers).status_code == 403
    assert call(place, f"/{team}/invitation", method="DELETE").status_code == 204
    again, other = handoff(post(place, ticket(subject), team_id=team))
    assert again["token"] != profile["token"] and again["team"]["member_id"] == profile["team"]["member_id"]
    assert client.get(f"/creator/assistant/get_assistant/{aid}", headers=other).status_code == 200
    assert post(place, ticket(subject, instance="different"), team_id=team).status_code == 403
    assert post(place, ticket("different"), team_id=team).status_code == 403
    member = profile["team"]["member_id"]
    assert call(place, f"/{team}/members/{member}", method="DELETE").status_code == 204
    assert post(place, ticket(subject), team_id=team).status_code == 403
    for previous in (headers, other):
        assert client.get("/creator/teams/session", headers=previous).status_code == 401
    assert count_creators(db) == count


def test_instructor_ticket_installation_and_launch_window_are_required(place):
    team = make(place, "Practice")["team_id"]
    code = invite(place, team)
    for proof in ("", "nonsense", ticket("teacher", instance=""),
                  ticket("teacher", launched_at=teams.now()-onboarding.ACTIVITY_SESSION_SECONDS-5),
                  place["people"]["member"][1]["Authorization"].split()[1]):
        assert post(place, proof, team_code=code, roles="Instructor").status_code == 403
    assert len(call(place, f"/{team}").json()["members"]) == 1
    assert post(place, ticket("teacher"), team_code="old", team_id=team).status_code == 403
    assert post(place, ticket("teacher"), team_code="TEAM-" + "A" * 1000).status_code == 403


def test_guesses_are_limited_separately_from_organization_codes(place):
    team = make(place, "Teams")["team_id"]
    code = invite(place, team)
    proof = ticket(uuid4().hex)
    for _ in range(onboarding.MAX_FAILED_ATTEMPTS):
        assert post(place, proof, team_code="wrong").status_code == 403
    assert post(place, proof, team_code=code).status_code == 429
    assert len(call(place, f"/{team}").json()["members"]) == 1


def test_a_registration_can_only_reach_its_own_organizations_and_is_rechecked(place):
    team = make(place, "Registration")["team_id"]
    code = invite(place, team)
    store = Store(place["db"])
    data = dict(name="Test school", issuer="https://school.example", client_id=uuid4().hex,
        authorization_url="https://school.example/auth", token_url="https://school.example/token",
        jwks_url="https://school.example/jwks", deployment_ids=["course"],
        organization_ids=[place["orgs"]["other"]], service_origins=["https://school.example"], enabled=True)
    rid = store.save_registration(data)
    instance = store.instance_handle(rid, "course", store.installation_for(store.registration(rid), "school.example"))
    def proof():
        return ticket("reader", instance=instance, protocol="1.3")
    assert post(place, proof(), team_code=code).status_code == 403
    store.save_registration({**data, "organization_ids": [place["orgs"]["home"]]}, rid)
    _, headers = handoff(post(place, proof(), team_code=code))
    assert place["client"].get("/creator/teams/session", headers=headers).status_code == 200
    store.save_registration(data, rid)
    assert place["client"].get("/creator/teams/session", headers=headers).status_code == 401
    assert post(place, proof(), team_id=team).status_code == 403
