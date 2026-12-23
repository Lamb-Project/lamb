"""An activity invitation cannot be used for a second course, an instructor or a personal session."""
from types import SimpleNamespace
from uuid import uuid4
import json
import re

import pytest
from fastapi import HTTPException

from lamb import lti_router as lti, lti_onboarding as onboarding
from lamb.modules.teams import pages
from lamb.teams import service as teams
from tests.test_admin_keys import place
from tests.test_team_guests import count_creators, handoff, ticket
from tests.test_team_workspace import create
from tests.test_teams import call, enable, join, make

LTI = "/lamb/v1/lti"
PATH = "/lamb/v1/modules/teams"


def instructor(place):
    db, org = place["db"], place["orgs"]["home"]
    enable(place)
    uid = "teacher-" + uuid4().hex[:8]
    proof = onboarding.read_ticket(ticket(uid))
    output = onboarding.redeem(db, lti.manager, proof, onboarding.create_code(db, org)["code"])
    assert output.ok, output.reason
    token = onboarding.creator_session(db, lti.manager, proof, output.creator_user["id"])
    place["people"][uid] = (output.creator_user, {"Authorization": "Bearer " + token})
    return uid, make(place, "Methods & maps", uid)["team_id"]


def setup(place, uid, team, link, course="math", instance="campus"):
    token = lti._create_setup_jwt([], uid, "", link, course, "Calculus", instance, launched_at=teams.now())
    return dict(token=token, activity_type="teams", team_id=team, organization_id=place["orgs"]["home"])


def configure(place, uid, team):
    link = uuid4().hex
    res = place["client"].post(LTI + "/configure", json=setup(place, uid, team, link))
    assert res.status_code == 200, res.text
    prefix, proof = res.json()["redirect_url"].split("#")
    assert prefix == PATH + "/manage" and "no-store" in res.headers["cache-control"]
    return link, proof


def issue(place, proof):
    resp = place["client"].post(PATH + "/manage", data={"ticket": proof, "action": "issue"})
    assert resp.status_code == 200, resp.text
    assert "Methods &amp; maps" in resp.text and "no-store" in resp.headers["cache-control"]
    return re.search("<code data-team-code>([^<]+)", resp.text)[1]


def page(link, who, instructor=False, *, course="math", instance="campus"):
    ctx = SimpleNamespace(resource_link_id=link, context_id=course, lms_user_id=who, display_name="Ana",
                          lms_instance=instance, launched_at=teams.now())
    return pages.launch(ctx, instructor=instructor).body.decode()


def form(html):
    return html.split('name="ticket" value="')[1].split('"')[0]


def study(place, proof, code=""):
    return place["client"].post(PATH + "/open", data={"ticket": proof, "team_code": code})


def test_owner_can_offer_only_their_teams_in_the_original_course(place):
    client, db = place["client"], place["db"]
    uid, team = instructor(place)
    other_uid, other = instructor(place)
    data = setup(place, uid, team, uuid4().hex)
    info = client.get(LTI + "/setup/info", params={"token": data["token"]}).json()
    key = str(place["orgs"]["home"])
    assert "teams" in info["org_modules"][key]
    assert info["org_teams"][key] == [{"id": team, "name": "Methods & maps"}]
    for wrong in (True, str(team), other, None):
        assert client.post(LTI + "/configure", json={**data, "team_id": wrong}).status_code == 403
    for empty in ({"instance": ""}, {"course": ""}):
        body = setup(place, uid, team, uuid4().hex, **empty)
        assert client.post(LTI + "/configure", json=body).status_code == 403
    for extra in ({"chat_visibility_enabled": True}, {"assistant_ids": [place["assistants"]["published"]]}):
        assert client.post(LTI + "/configure", json={**data, **extra}).status_code == 400
    res = client.post(LTI + "/configure", json={**data, "course": "wrong", "deadline": "2028", "instance": "wrong"})
    assert res.status_code == 200, res.text
    assert client.post(LTI + "/configure", json=data).status_code == 400
    with teams.connection(db) as (c, p):
        row = c.execute(f"SELECT * FROM {p}lti_activities WHERE owner_email=? AND activity_type='teams'",
                        (place["people"][uid][0]["user_email"],)).fetchone()
    assert not row["chat_visibility_enabled"] and not db.get_activity_assistants(row["id"])
    link = row["resource_link_id"]
    assert json.loads(row["setup_config"]) == {"team_id": team, "instance": "campus", "course": "math", "link": link}
    for params in ({"who": other_uid, "instructor": True}, {"who": uid, "instance": "second"},
                   {"who": "student", "course": "art"}):
        with pytest.raises(HTTPException) as exc:
            page(link, **params)
        assert exc.value.status_code == 403
    issue(place, form(page(link, uid, instructor=True)))
    assert "data-team-code" not in page(link, uid, instructor=True)


def test_two_activities_on_one_team_cannot_exchange_codes_or_memberships(place):
    client, db = place["client"], place["db"]
    uid, team = instructor(place)
    link, owner = configure(place, uid, team)
    second, other_owner = configure(place, uid, team)
    old = issue(place, owner)
    code = issue(place, owner)
    other_code = issue(place, other_owner)
    student = form(page(link, "one"))
    regular = call(place, f"/{team}/invitation", uid, "POST").json()["code"]
    assert join(place, code).status_code == 400
    assert study(place, owner, code).status_code == 403
    assert client.post(PATH + "/manage", data={"ticket": student, "action": "issue"}).status_code == 403
    cross_course = study(place, form(page(second, "one")), code)
    assert cross_course.status_code == 400 and "check the class code" in cross_course.text
    assert code not in cross_course.text and 'name="ticket"' not in cross_course.text
    for wrong in (old, other_code, regular):
        assert study(place, student, wrong).status_code == 400
    before = count_creators(db)
    profile, headers = handoff(study(place, student, code))
    assert profile["team"]["kind"] == "student" and profile["team"]["team_id"] == team
    aid = create(place, headers)
    assert db.get_assistant_by_id(aid).organization_id == place["orgs"]["home"]
    assert client.get("/creator/teams", headers=headers).status_code == 403
    assert count_creators(db) == before
    assert client.post(PATH + "/manage", data={"ticket": owner, "action": "revoke"}).status_code == 200
    assert study(place, form(page(link, "two")), code).status_code == 400
    assert "Join Team" in page(second, "one")
    assert study(place, form(page(second, "one"))).status_code == 404
    assert "Open Team" in page(link, "one")
    _, fresh = handoff(study(place, form(page(link, "one"))))
    assert client.get("/creator/teams/session", headers=fresh).status_code == 200
    member = profile["team"]["member_id"]
    assert call(place, f"/{team}/members/{member}", uid, "DELETE").status_code in (200, 204)
    for h in (headers, fresh):
        assert client.get("/creator/teams/session", headers=h).status_code == 401
    assert db.get_assistant_by_id(aid)
    assert "Join Team" in page(link, "one")


def test_disabled_activity_ends_open_sessions_and_invalidates_forms(place):
    db, client = place["db"], place["client"]
    uid, team = instructor(place)
    link, owner = configure(place, uid, team)
    code = issue(place, owner)
    student = form(page(link, "learner"))
    _, headers = handoff(study(place, student, code))
    activity = db.get_lti_activity_by_resource_link(link)
    assert db.update_lti_activity(activity["id"], status="inactive")
    assert client.get("/creator/teams/session", headers=headers).status_code == 401
    assert study(place, student, code).status_code == 403
    assert client.post(PATH + "/manage", data={"ticket": owner, "action": "issue"}).status_code == 403


def test_repeated_wrong_class_codes_are_limited_per_learner(place):
    uid, team = instructor(place)
    link, owner = configure(place, uid, team)
    code = issue(place, owner)
    for _ in range(onboarding.MAX_FAILED_ATTEMPTS):
        assert study(place, form(page(link, "no-code")), "wrong").status_code == 400
    assert study(place, form(page(link, "no-code")), code).status_code == 429
    handoff(study(place, form(page(link, "other-learner")), code))


def test_only_the_owner_can_select_a_team_publication_for_another_class(place):
    client, db = place["client"], place["db"]
    uid, team = instructor(place)
    other_uid, _ = instructor(place)
    invitation = call(place, f"/{team}/invitation", uid, "POST").json()["code"]
    assert join(place, invitation, other_uid).status_code == 200
    def headers(who):
        token = call(place, f"/{team}/session", who, "POST").json()["token"]
        return {"Authorization": "Bearer " + token}

    aid = create(place, headers(other_uid))
    def offered(who):
        payload = setup(place, who, team, uuid4().hex)
        info = client.get(LTI + "/setup/info", params={"token": payload["token"]}).json()
        return {row["id"]: row for row in info["orgs_with_assistants"][str(place["orgs"]["home"])]}

    assert aid not in offered(uid)
    url = f"/creator/assistant/publish/{aid}"
    assert client.put(url, headers=headers(uid), json={"publish_status": True}).status_code == 200
    item = offered(uid)[aid]
    assert item["access_type"] == "team" and item["owner_name"].endswith("Methods & maps")
    assert aid not in offered(other_uid)
    assert aid not in {a["id"] for a in db.get_published_assistants_for_org_user(
        place["orgs"]["other"], place["people"][uid][0]["id"], place["people"][uid][0]["user_email"])}
    for user, expected in ((other_uid, 400), (uid, 200)):
        payload = setup(place, user, team, uuid4().hex)
        response = client.post(LTI + "/configure", json={**payload, "activity_type": "chat", "assistant_ids": [aid]})
        assert response.status_code == expected, response.text


def test_workshop_management_requires_the_course_launch(place):
    db, client = place["db"], place["client"]
    uid, team = instructor(place)
    other, _ = instructor(place)
    link, _ = configure(place, uid, team)
    activity = db.get_lti_activity_by_resource_link(link)
    lti.activity_access.record_launch(db, activity, {"lti_lms_user_id": other, "lti_lms_instance": "campus"})
    for who in (uid, other):
        headers = place["people"][who][1]
        rows = client.get("/creator/activities", headers=headers).json()["activities"]
        row = next(item for item in rows if item["id"] == activity["id"])
        assert row["can_manage"] is False
        # The full app also has a GET fallback for the web client.
        response = client.post(f"/creator/activities/{activity['id']}/open", headers=headers)
        assert response.status_code in (404, 405)
    assert all(route.path != "/creator/activities/{activity_id}/open" for route in client.app.routes)
    old = pages._ticket("teams.manage", {"lti_activity_id": activity["id"], "lti_resource_link_id": link,
                                          "activity_creator_id": place["people"][uid][0]["id"]})
    assert client.post(PATH + "/manage", data={"ticket": old}).status_code == 403
    issue(place, form(page(link, uid, instructor=True)))
