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


def report(place, proof):
    resp = place["client"].post(PATH + "/manage", data={"ticket": proof})
    assert resp.status_code == 200 and "no-store" in resp.headers["cache-control"]
    assert "Methods &amp; maps" in resp.text and "data-team-code" not in resp.text
    return resp.text


def page(link, who, instructor=False, *, course="math", instance="campus"):
    ctx = SimpleNamespace(resource_link_id=link, context_id=course, lms_user_id=who, display_name="Ana",
                          lms_instance=instance, launched_at=teams.now())
    db = pages.database()
    row = db.get_lti_activity_by_resource_link(link)
    from lamb.teams import workshop
    workshop.validate_launch(row, instance, course)
    lti.activity_access.record_launch(db, row, {"lti_lms_instance":instance, "lti_lms_user_id":who,
        "lti_display_name":"Ana", "lti_context_id":course}, instructor=instructor)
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
    # Setup without an instructor launch of the saved workshop cannot edit it.
    assert client.post(LTI + "/configure", json=data).status_code == 403
    with teams.connection(db) as (c, p):
        row = c.execute(f"SELECT * FROM {p}lti_activities WHERE owner_email=? AND activity_type='teams'",
                        (place["people"][uid][0]["user_email"],)).fetchone()
    assert not row["chat_visibility_enabled"] and not db.get_activity_assistants(row["id"])
    link = row["resource_link_id"]
    assert json.loads(row["setup_config"]) == {"team_id": team, "instance": "campus", "course": "math", "link": link}
    report(place, form(page(link, other_uid, instructor=True)))
    for params in ({"who": uid, "instance": "second"},
                   {"who": "student", "course": "art"}):
        with pytest.raises(HTTPException) as exc:
            page(link, **params)
        assert exc.value.status_code == 403
    report(place, form(page(link, uid, instructor=True)))
    assert "data-team-code" not in page(link, uid, instructor=True)


def test_two_workshops_have_separate_students_resources_and_logs(place):
    client, db = place["client"], place["db"]
    uid, team = instructor(place)
    link, owner = configure(place, uid, team)
    second, other_owner = configure(place, uid, team)
    student = form(page(link, "one"))
    regular = call(place, f"/{team}/invitation", uid, "POST").json()["code"]
    assert study(place, owner).status_code == 403
    assert client.post(PATH + "/manage", data={"ticket": student}).status_code == 403
    assert study(place, student, regular).status_code == 400
    assert client.post(PATH + "/manage", data={"ticket": owner, "action": "issue"}).status_code == 400
    with teams.connection(db) as (c, p):
        before = c.execute(f"SELECT count(*) FROM {p}lti_creators").fetchone()[0]
    profile, headers = handoff(study(place, student))
    assert profile["team"]["kind"] == "student" and profile["team"]["team_id"] == team
    assert profile["team"]["member_id"] is None
    aid = create(place, headers)
    assert db.get_assistant_by_id(aid).organization_id == place["orgs"]["home"]
    assert client.get("/creator/teams", headers=headers).status_code == 403
    assert "workshop.enter" in report(place, owner)
    assert "workshop.enter" not in report(place, other_owner)
    again, fresh = handoff(study(place, form(page(link, "one"))))
    assert again["team"] == profile["team"]
    other, outside = handoff(study(place, form(page(second, "one"))))
    assert other["team"]["student_id"] != profile["team"]["student_id"]
    detail = f"/creator/assistant/get_assistant/{aid}"
    assert client.get(detail, headers=fresh).status_code == 200
    assert client.get(detail, headers=outside).status_code == 404
    with teams.connection(db) as (c, p):
        assert c.execute(f"SELECT count(*) FROM {p}lti_creators").fetchone()[0] == before
        assert not c.execute(f"SELECT 1 FROM {p}team_members WHERE team_id=? AND kind='student'", (team,)).fetchone()


def test_disabled_activity_ends_open_sessions_and_invalidates_forms(place):
    db, client = place["db"], place["client"]
    uid, team = instructor(place)
    link, owner = configure(place, uid, team)
    student = form(page(link, "learner"))
    _, headers = handoff(study(place, student))
    activity = db.get_lti_activity_by_resource_link(link)
    assert db.update_lti_activity(activity["id"], status="inactive")
    assert client.get("/creator/teams/session", headers=headers).status_code == 401
    assert study(place, student).status_code == 403
    assert client.post(PATH + "/manage", data={"ticket": owner}).status_code == 403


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
    for user, expected in ((other_uid, 403), (uid, 200)):
        payload = setup(place, user, team, uuid4().hex)
        response = client.post(LTI + "/configure", json={**payload, "activity_type": "chat", "assistant_ids": [aid]})
        assert response.status_code == expected, response.text


def test_an_activity_of_a_team_uses_the_assistants_of_the_team_from_the_start(place):
    client, db = place["client"], place["db"]
    uid, team = instructor(place)
    person, home = place["people"][uid][0], place["orgs"]["home"]
    session = {"Authorization": "Bearer " + call(place, f"/{team}/session", uid, "POST").json()["token"]}
    of_team, personal = create(place, session), create(place, place["people"][uid][1])
    for aid, who in ((of_team, session), (personal, place["people"][uid][1])):
        assert client.put(f"/creator/assistant/publish/{aid}", headers=who, json={"publish_status": True}).status_code == 200

    link = uuid4().hex
    data = {**setup(place, uid, team, link), "activity_type": "chat"}
    info = client.get(LTI + "/setup/info", params={"token": data["token"]}).json()
    # For a personal activity both serve. For one of the Team only its own does.
    assert {row["id"] for row in info["orgs_with_assistants"][str(home)]} == {of_team, personal}
    assert [row["id"] for row in info["team_assistants"][str(team)]] == [of_team]
    assert client.post(LTI + "/configure", json={**data, "assistant_ids": [personal]}).status_code == 400
    assert db.get_lti_activity_by_resource_link(link) is None
    assert client.post(LTI + "/configure", json={**data, "assistant_ids": [of_team]}).status_code == 200

    # The page that opens it again offers what was saved.
    activity = db.get_lti_activity_by_resource_link(link)
    claims = {"lti_type": "dashboard", "lti_activity_id": activity["id"], "lti_resource_link_id": link,
              "lti_lms_user_id": uid, "lti_lms_instance": "campus", "lti_launched_at": teams.now()}
    account = lti.activity_access.selection_account(db, activity, claims)
    offered = db.get_published_assistants_for_org_user(home, account["id"], account["user_email"])
    assert [row["id"] for row in offered] == [of_team] and account["id"] == team != person["id"]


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
    report(place, form(page(link, uid, instructor=True)))


def test_an_instructor_launch_of_a_team_activity_joins_the_team_like_a_code(place):
    """It is one of the routes into the Team, also for someone who was removed before."""
    client, db = place["client"], place["db"]
    uid, team = instructor(place)
    link, _ = configure(place, uid, team)
    colleague = "colleague-" + uuid4().hex[:8]
    person = teams.lms_actor("campus", colleague, "Ana")

    def enter():
        proof = form(page(link, colleague, instructor=True))
        report(place, proof)
        assert client.post(PATH + "/manage", data={"ticket": proof, "action": "staff"}).status_code == 200
        return teams.mine(db, person)["teams"]

    member, = enter()
    assert member["team_id"] == team and member["role"] == "member"
    removed = call(place, f"/{team}/members/{member['member_id']}", uid, "DELETE")
    assert removed.status_code == 204 and teams.mine(db, person)["teams"] == []
    assert enter() == [member]
    page(link, "student-" + colleague)
    assert teams.mine(db, teams.lms_actor("campus", "student-" + colleague, "Ana"))["teams"] == []


def test_a_workshop_student_deletes_only_their_own_draft(place):
    client = place["client"]
    uid, team = instructor(place)
    link, _ = configure(place, uid, team)
    second, _ = configure(place, uid, team)
    _, headers = handoff(study(place, form(page(link, "one"))))
    _, classmate = handoff(study(place, form(page(link, "two"))))
    _, outside = handoff(study(place, form(page(second, "one"))))
    aid = create(place, headers)
    path = f"/creator/assistant/delete_assistant/{aid}"

    def offered(who):
        rows = client.get("/creator/assistant/get_assistants?limit=100", headers=who).json()["assistants"]
        return [row["can_delete_team_draft"] for row in rows if row["id"] == aid]

    assert offered(headers) == [True] and offered(classmate) == [False]
    assert client.delete(path, headers=classmate).status_code == 403
    assert client.delete(path, headers=outside).status_code in (403, 404)
    assert client.delete(path, headers=headers).status_code == 200
    assert offered(headers) == []


def test_a_co_owner_without_an_account_sets_up_activities_of_their_teams_only(place, monkeypatch):
    client, db, home = place["client"], place["db"], place["orgs"]["home"]
    uid, team = instructor(place)
    _, other = instructor(place)
    session = {"Authorization": "Bearer " + call(place, f"/{team}/session", uid, "POST").json()["token"]}
    of_team, personal = create(place, session), create(place, place["people"][uid][1])
    for aid, who in ((of_team, session), (personal, place["people"][uid][1])):
        assert client.put(f"/creator/assistant/publish/{aid}", headers=who, json={"publish_status": True}).status_code == 200
    joan = "joan-" + uuid4().hex[:8]
    code = call(place, f"/{team}/invitation", uid, "POST").json()["code"]
    profile, _ = handoff(client.post(LTI + "/teams/guest", data={"ticket": ticket(joan), "team_code": code}))
    member = f"/{team}/members/{profile['team']['member_id']}"

    def launch(roles="Instructor", who=joan):
        monkeypatch.setattr(lti.manager, "get_lti_credentials", lambda: ("key", "a-long-test-secret-for-lti-1234567890"))
        monkeypatch.setattr(lti.manager, "validate_oauth_signature", lambda *a: True)
        monkeypatch.setattr("lamb.lti_security.stale_launch", lambda *a: "")
        return client.post(LTI + "/launch", follow_redirects=False, data={
            "oauth_consumer_key": "key", "resource_link_id": uuid4().hex, "user_id": who, "roles": roles,
            "context_id": "math", "tool_consumer_instance_guid": "campus", "lis_person_name_full": "Joan"})

    def info(token):
        return client.get(LTI + "/setup/info", params={"token": token})

    def configure_as_joan(**changes):
        body = {**setup(place, joan, team, uuid4().hex), "activity_type": "chat", "assistant_ids": [of_team], **changes}
        return client.post(LTI + "/configure", json=body), body

    # A member who is not a co-owner still gets the page with the code.
    assert "creator-code" in launch().text and info(setup(place, joan, team, "x")["token"]).status_code == 403
    assert configure_as_joan()[0].status_code == 403
    accounts = count_creators(db)
    assert call(place, member + "/co-owner", uid, "PUT", {"enabled": True}).status_code == 204

    moved = launch()
    assert moved.status_code == 303 and "/m/chat/setup?token=" in moved.headers["location"]
    page_data = info(moved.headers["location"].split("token=")[1]).json()
    key = str(home)
    assert page_data["team_only"] == [home] and page_data["creator_access"] == []
    assert page_data["org_teams"] == {key: [{"id": team, "name": "Methods & maps"}]}
    assert [a["id"] for a in page_data["orgs_with_assistants"][key]] == [of_team]
    assert set(page_data["org_modules"][key]) == {"chat", "teams"}
    # Never on a student launch, nor from another LMS.
    assert launch("Learner").status_code == 200
    assert info(setup(place, joan, team, "x", instance="second")["token"]).status_code == 403

    for changes, status in (({"team_id": None}, 403), ({"team_id": other}, 403), ({"team_id": str(team)}, 403),
                            ({"organization_id": place["orgs"]["other"]}, 403), ({"assistant_ids": [personal]}, 400),
                            ({"activity_type": "llm_access", "assistant_ids": []}, (400, 403))):
        reply, body = configure_as_joan(**changes)
        assert reply.status_code in (status if isinstance(status, tuple) else (status,)), (changes, reply.text)

    reply, body = configure_as_joan()
    assert reply.status_code == 200, reply.text
    link = lti.lamb_auth.decode_token(body["token"])["lti_resource_link_id"]
    activity = db.get_lti_activity_by_resource_link(link)
    claims = {"lti_type": "dashboard", "lti_activity_id": activity["id"], "lti_resource_link_id": link,
              "lti_lms_user_id": joan, "lti_lms_instance": "campus", "lti_launched_at": teams.now()}
    assert lti.activity_access.selection_account(db, activity, claims)["id"] == team
    assert activity["owner_name"] == "Instructor"
    reply, _ = configure_as_joan(activity_type="teams", assistant_ids=[])
    assert reply.status_code == 200, reply.text
    assert count_creators(db) == accounts

    # The page behind the link opens the Team, or takes a code and goes back.
    page_with_code = client.get(LTI + "/onboarding", params={"token": moved.headers["location"].split("token=")[1]}).text
    assert "Methods &amp; maps" in page_with_code and "Back to the activity setup" in page_with_code

    # With an account of their own in the organization, the ordinary setup returns.
    assert call(place, member + "/co-owner", uid, "PUT", {"enabled": False}).status_code == 204
    assert configure_as_joan()[0].status_code == 403
    assert call(place, member + "/co-owner", uid, "PUT", {"enabled": True}).status_code == 204
    proof = onboarding.read_ticket(ticket(joan))
    assert onboarding.redeem(db, lti.manager, proof, onboarding.create_code(db, home)["code"]).ok
    mine = info(setup(place, joan, team, uuid4().hex)["token"]).json()
    assert mine["team_only"] == [] and mine["org_teams"][key] == [{"id": team, "name": "Methods & maps"}]
    assert configure_as_joan()[0].status_code == 200
