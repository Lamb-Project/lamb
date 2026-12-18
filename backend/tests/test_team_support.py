"""Only an existing, live platform-admin takeover can inspect the supported Creator's Team."""
import json

import pytest

from lamb.teams import service
from tests.test_admin_keys import place
from tests import test_team_workspace as work
from tests import test_team_workshop as course
from tests.test_teams import call, invite, join, make

TEAMS = "/creator/teams"
CURRENT = "/creator/takeover/current"
END = "/creator/takeover/end"
ASSISTANTS = "/creator/assistant"


def start(place, actor="system", who="member"):
    user = place["people"][who][0]
    resp = place["client"].post(f"/creator/admin/users/{user['id']}/takeover",
                                headers=place["people"][actor][1])
    assert resp.status_code == 200
    return {"Authorization": "Bearer " + resp.json()["token"]}


def support_view(place, team, acting):
    client = place["client"]
    current = client.get(CURRENT, headers=acting)
    assert current.status_code == 200
    assert "no-store" in current.headers["cache-control"]
    assert team in {t["team_id"] for t in current.json()["teams"]}
    result = client.post(f"{TEAMS}/{team}/session", headers=acting)
    assert result.status_code == 201, result.text
    data = result.json()
    assert data["support"] is True and data["expires_at"] <= current.json()["expires_at"]
    return {"Authorization": "Bearer " + data["token"]}


def test_only_platform_support_can_open_the_members_teams(place):
    team, owner, _, aid = make_lesson(place)
    client = place["client"]
    different_user = start(place, who="orgadmin")
    local = start(place, actor="orgadmin")
    assert client.get(CURRENT, headers=local).json().get("teams", []) == []
    for acting in (different_user, local):
        assert client.post(f"{TEAMS}/{team}/session", headers=acting).status_code in (403, 404)
    account = client.post(f"/creator/admin/users/{team}/takeover", headers=place["people"]["system"][1])
    assert account.status_code == 403
    acting = start(place)
    view = support_view(place, team, acting)
    details = f"{ASSISTANTS}/get_assistant/{aid}"
    response = client.get(details + "?search=private", headers=view)
    assert response.status_code == 200 and response.json()["system_prompt"] == "Original"
    assert response.json()["access_level"] == "read_only" and response.json()["is_owner"] is False
    with service.connection(place["db"]) as (c, p):
        audit = c.execute(f"""SELECT actor_user_id, target_id, details FROM {p}audit_log
            WHERE action='takeover.request' ORDER BY id DESC LIMIT 1""").fetchone()
    assert audit["actor_user_id"] == place["people"]["system"][0]["id"]
    assert audit["target_id"] == str(place["people"]["member"][0]["id"])
    assert json.loads(audit["details"]) == {
        "takeover_id": client.get(CURRENT, headers=acting).json()["takeover_id"],
        "method": "GET",
        "path": f"/creator/teams/{team}/assistant/get_assistant/{{assistant_id}}",
    }
    assert client.get(TEAMS + "/session", headers=view).json()["support"] is True
    assert client.get(TEAMS, headers=acting).status_code == 403
    assert client.get(CURRENT, headers=view).status_code == 403
    assert client.post(f"{TEAMS}/{team}/invitation", headers=acting).status_code == 403
    assert client.put(f"{ASSISTANTS}/publish/{aid}", headers=view, json={"publish_status": True}).status_code == 403
    assert client.put(f"{ASSISTANTS}/update_assistant/{aid}", headers=view,
                      json={"system_prompt": "Do not apply"}).status_code == 403
    assert client.delete(f"{ASSISTANTS}/delete_assistant/{aid}", headers=view).status_code == 403
    assert client.post("/creator/notepads", headers=view, json={}).status_code == 403
    assert client.get(details, headers=owner).json()["system_prompt"] == "Original"
    assert client.post(END, headers=acting).json() == {"ended": True}
    assert client.get(details, headers=view).status_code == 401
    assert client.get(details, headers=owner).status_code == 200
    assert client.get("/creator/user/takeover-notices", headers=place["people"]["member"][1]).json()["notices"]
    events = call(place, f"/{team}/history").json()
    assert "support.enter" in {row["event"] for row in events}
    assert all(row["event"] != "update_assistant_proxy" for row in events)


def make_lesson(place):
    team, owner, member = work.pair(place)
    return team, owner, member, work.create(place, member)


def test_return_to_support_cannot_keep_a_grant_or_change_the_link_to_a_different_support_session(place):
    team = make(place)["team_id"]
    client = place["client"]
    acting = start(place)
    first = support_view(place, team, acting)
    second = start(place)
    other = support_view(place, team, second)
    token = first["Authorization"]
    path = TEAMS + "/session"
    for changed in (token.split(".")[0], token.split(".")[0] + "." + other["Authorization"].split(".")[-1]):
        assert client.get(path, headers={"Authorization": changed}).status_code == 401
    assert client.delete(path, headers=first).status_code == 204
    assert client.get(path, headers=first).status_code == 401
    assert client.get(CURRENT, headers=acting).json()["active"]
    assert client.post(END, headers=acting).status_code == 200
    assert client.get(path, headers=other).status_code == 200
    assert client.post(END, headers=second).status_code == 200
    assert client.get(path, headers=other).status_code == 401


def test_removing_a_visitor_closes_their_support_view_and_hides_the_team(place):
    client = place["client"]
    team = make(place)["team_id"]
    visitor = join(place, invite(place, team)).json()
    acting = start(place, who="stranger")
    view = support_view(place, team, acting)
    assert call(place, f"/{team}/members/{visitor['member_id']}", method="DELETE").status_code == 204
    assert client.get(TEAMS + "/session", headers=view).status_code == 401
    assert team not in {t["team_id"] for t in client.get(CURRENT, headers=acting).json()["teams"]}
    assert client.post(f"{TEAMS}/{team}/session", headers=acting).status_code == 403


@pytest.mark.parametrize("reason", ["expired", "target_disabled", "role_removed"])
def test_support_requires_a_current_authorization_on_every_read(place, reason):
    team = make(place)["team_id"]
    client, db = place["client"], place["db"]
    acting = start(place)
    view = support_view(place, team, acting)
    support_id = client.get(CURRENT, headers=acting).json()["takeover_id"]
    actor, target = (place["people"][who][0]["id"] for who in ("system", "member"))
    with service.connection(db, write=True) as (c, p):
        if reason == "expired":
            c.execute(f"UPDATE {p}account_takeovers SET expires_at=1 WHERE id=?", (support_id,))
        elif reason == "target_disabled":
            c.execute(f"UPDATE {p}Creator_users SET enabled=0 WHERE id=?", (target,))
        else:
            c.execute(f"UPDATE {p}Creator_users SET role='user' WHERE id=?", (actor,))
    try:
        assert client.get(TEAMS + "/session", headers=view).status_code == 401
    finally:
        with service.connection(db, write=True) as (c, p):
            c.execute(f"UPDATE {p}Creator_users SET role='admin' WHERE id=?", (actor,))
            c.execute(f"UPDATE {p}Creator_users SET enabled=1 WHERE id=?", (target,))
    assert client.get(TEAMS + "/session", headers=view).status_code == 401


def test_teacher_support_uses_the_linked_lms_identity_only(place):
    uid, team = course.instructor(place)
    _, other = course.instructor(place)
    acting = start(place, who=uid)
    view = support_view(place, team, acting)
    who = place["client"].get(TEAMS + "/session", headers=view).json()["team"]
    assert who["kind"] == "instructor" and who["team_id"] == team
    assert place["client"].post(f"{TEAMS}/{other}/session", headers=acting).status_code == 403
