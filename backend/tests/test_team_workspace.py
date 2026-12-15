"""Creator resource routes keep the workspace, its people and their own accounts distinct."""
import json
from uuid import uuid4

import pytest

from lamb import access_keys
from lamb.teams import service as teams, workspace
from tests.test_admin_keys import place
from tests.test_teams import call, invite, join, make


def enter(place, team, who="member"):
    opened = call(place, f"/{team}/session", who, "POST")
    assert opened.status_code == 201, opened.text
    data = opened.json()
    assert data["team"]["display_name"] == who and data["personal"]
    assert teams.now() < data["expires_at"] <= teams.now() + 14400
    return {"Authorization": "Bearer " + data["token"]}


def pair(place):
    team = make(place, "Methods " + uuid4().hex[:6])["team_id"]
    assert call(place, f"/{team}/session", "stranger", "POST").status_code == 404
    assert join(place, invite(place, team)).status_code == 200
    return team, enter(place, team), enter(place, team, "stranger")


def create(place, headers):
    created = place["client"].post("/creator/assistant/create_assistant", headers=headers, json={
        "name": "Lesson-" + uuid4().hex[:8], "description": "First", "system_prompt": "Original",
        "owner": place["people"]["stranger"][0]["email"], "organization_id": place["orgs"]["other"],
        "metadata": json.dumps({"prompt_processor": "simple_augment", "rag_processor": "no_rag",
                                "connector": "bypass", "llm": "debug-bypass"}),
    })
    assert created.status_code in (200, 201), created.text
    return created.json()["assistant_id"]


def test_team_session_cannot_be_used_as_a_creator_or_admin(place):
    team, owner, member = pair(place)
    client = place["client"]
    for headers in (owner, member):
        who = client.get("/creator/teams/session", headers=headers)
        assert who.status_code == 200, who.text
        assert who.json()["team"]["team_id"] == team
        assert who.json()["team"]["role"] == ("owner" if headers == owner else "member")
        ident = client.get("/creator/me", headers=headers).json()["data"]
        assert ident["user_id"] == team and ident["role"] == "user" and ident["lti_organizations"] == []
        assert ident["organization"]["id"] == place["orgs"]["home"]
        assert "config" not in ident and "token" not in who.json()
        for path in ("/teams", "/teams/" + str(team), "/users", "/admin/org-admin/settings/teams",
                     "/moodle/connection", "/user/profile", "/assistant/1/usage"):
            assert client.get("/creator" + path, headers=headers).status_code == 403, path
        assert client.post(f"/creator/teams/{team}/session", headers=headers).status_code == 403
        assert client.post("/creator/lti/switch-organization", headers=headers, json={}).status_code == 403
        assert client.get("/creator/assistant/get_assistant/" + str(place["assistants"]["published"]),
                          headers=headers).status_code == 404
        assert access_keys.from_bearer(place["db"], headers["Authorization"].split()[1]) is None
    assert client.delete("/creator/teams/session", headers=owner).status_code == 204
    assert client.get("/creator/teams/session", headers=owner).status_code == 401
    assert client.get("/creator/teams/session", headers=member).status_code == 200
    assert call(place, "/session").status_code == 403


def test_the_team_owns_work_and_retains_it_after_member_removal(place):
    team, owner, member = pair(place)
    client, db = place["client"], place["db"]
    aid = create(place, member)
    detail = f"/creator/assistant/get_assistant/{aid}"
    entry = client.get(detail, headers=owner)
    assert entry.status_code == 200, entry.text
    saved = db.get_assistant_by_id(aid)
    assert saved.owner == db.get_creator_user_by_id(team)["user_email"]
    assert saved.organization_id == place["orgs"]["home"]
    another = enter(place, make(place, "New Team")["team_id"])
    for headers in (another, place["people"]["member"][1], place["people"]["stranger"][1]):
        assert client.get(detail, headers=headers).status_code in (403, 404)
    who = client.get("/creator/teams/session", headers=member).json()["team"]["member_id"]
    other_session = enter(place, team, "stranger")
    assert call(place, f"/{team}/members/{who}", method="DELETE").status_code == 204
    for headers in (member, other_session):
        assert client.get(detail, headers=headers).status_code == 401
    assert client.get(detail, headers=owner).status_code == 200
    assert client.get("/creator/me", headers=place["people"]["stranger"][1]).status_code == 200
    events = call(place, f"/{team}/history").json()
    assert any(e["member_id"] == who and e["event"] == "create_assistant_directly"
               and e["resource"] == str(aid) for e in events)


def test_published_work_is_live_but_only_the_owner_controls_publication(place):
    team, owner, member = pair(place)
    client = place["client"]
    aid = create(place, member)
    publish = f"/creator/assistant/publish/{aid}"
    delete = f"/creator/assistant/delete_assistant/{aid}"
    edits = f"/creator/assistant/update_assistant/{aid}"
    assert client.put(publish, headers=member, json={"publish_status": True}).status_code == 403
    result = client.put(publish, headers=owner, json={"publish_status": True})
    assert result.status_code == 200, result.text
    before = place["db"].get_assistant_by_id_with_publication(aid)
    assert before["published"]
    assert client.put(publish, headers=member, json={"publish_status": False}).status_code == 403
    assert client.delete(delete, headers=member).status_code == 403
    assert client.delete(delete, headers=owner).status_code == 409
    assert client.patch(f"/creator/assistant/{aid}/enabled", headers=member, json={"enabled": False}).status_code == 403
    result = client.put(edits, headers=member, json={"system_prompt": "Changed by a colleague"})
    assert result.status_code == 200, result.text
    saved = place["db"].get_assistant_by_id_with_publication(aid)
    assert saved["system_prompt"] == "Changed by a colleague"
    assert saved["published"] and saved["oauth_consumer_name"] == before["oauth_consumer_name"]
    assert client.put(publish, headers=owner, json={"publish_status": False}).status_code == 200
    result = client.delete(delete, headers=member)
    assert result.status_code in (200, 204), result.text
    assert not place["db"].get_assistant_by_id(aid).enabled
    history = call(place, f"/{team}/history").json()
    changed = next(e for e in history if e["event"] == "update_assistant_proxy")
    assert (changed["resource"], changed["display_name"], changed["status"]) == (str(aid), "stranger", 200)
    assert "Changed by" not in json.dumps(history)


def test_a_workspace_uses_the_host_and_never_resumes_a_private_conversation(place):
    team, owner, member = pair(place)
    aid = create(place, owner)
    client, db = place["client"], place["db"]
    token = member["Authorization"].split()[1]
    ctx = workspace.resolve(db, token)
    key = access_keys.for_creator(db, ctx)
    assert key.owner_user_id == team and key.organization_id == place["orgs"]["home"]
    assert access_keys.opens(db, key, aid)
    assert not access_keys.opens(db, key, place["assistants"]["published"])
    chat = f"/creator/assistant/{aid}/chat/completions"
    body = {"messages": [{"role": "user", "content": "Temporary"}], "stream": False, "persist_chat": True}
    result = client.post(chat, headers=member, json={**body, "chat_id": "someone-elses"})
    assert result.status_code == 403, result.text
    result = client.post(chat, headers=member, json=body)
    assert result.status_code == 200 and "Temporary" in result.text, result.text
    assert "chat_id" not in result.json() and "X-Chat-Id" not in result.headers
    cases = f"/creator/assistant/{aid}/tests"
    first = client.post(cases + "/scenarios", headers=member, json={"title": "First test", "message": "Test"})
    assert first.status_code == 200, first.text
    assert "First test" in client.get(cases + "/scenarios", headers=owner).text
    runs = client.post(cases + "/run", headers=member, json={})
    assert runs.status_code == 200 and runs.json()["count"] == 1, runs.text
    assert "Temporary" not in call(place, f"/{team}/history").text


def test_team_rubric_creation_edit_visibility_and_removal(place):
    team, owner, member = pair(place)
    client = place["client"]
    levels = [{"id": str(x), "score": x, "label": "Score " + str(x), "description": "Skill"} for x in (0, 10)]
    data = {"title": "Accuracy " + uuid4().hex[:6], "description": "Practice",
            "criteria": json.dumps([{"name": "Clear", "description": "Readable", "weight": 100, "levels": levels}])}
    result = client.post("/creator/rubrics", headers=member, data=data)
    assert result.status_code == 200, result.text
    url = "/creator/rubrics/" + result.json()["rubric"]["rubric_id"]
    result = client.put(url, headers=member, data={**data, "title": "Revised practice"})
    assert result.status_code == 200, result.text
    assert "Revised practice" in client.get(url, headers=owner).text
    assert client.put(url + "/visibility", headers=member, data={"is_public": "true"}).status_code == 403
    assert client.delete(url, headers=member).status_code == 200


def test_a_member_cannot_change_template_sharing_inside_an_edit(place):
    team, owner, member = pair(place)
    client = place["client"]
    root = "/creator/prompt-templates"
    body = {"name": "Team exercise", "system_prompt": "First"}
    assert client.post(root + "/create", headers=member, json={**body, "is_shared": True}).status_code == 403
    result = client.post(root + "/create", headers=member, json=body)
    assert result.status_code == 201, result.text
    url = root + "/" + str(result.json()["id"])
    assert client.put(url, headers=member, json={"is_shared": True}).status_code == 403
    assert client.put(url, headers=owner, json={"is_shared": True}).status_code == 200
    assert client.put(url, headers=member, json={"is_shared": False}).status_code == 403
    assert client.put(url, headers=member, json={"system_prompt": "Second"}).status_code == 200
    assert client.get(url, headers=owner).json()["is_shared"] is True


def test_originals_shared_with_team_stay_read_only_and_remain_revocable(place):
    team, owner, member = pair(place)
    db, client = place["db"], place["client"]
    creator, personal = place["people"]["member"]
    aid = create(place, personal)
    visibility = f"/creator/lamb/assistant-sharing/shares/{aid}"
    email = db.get_creator_user_by_id(team)["user_email"]
    granted = client.put(visibility, headers=personal, json={"user_emails": [email]})
    assert granted.status_code == 200 and db.is_assistant_shared_with_user(aid, team), granted.text
    original = f"/creator/assistant/get_assistant/{aid}"
    kb = uuid4().hex
    assert db.register_kb(kb, "Original", creator["id"], creator["organization_id"], is_shared=True)
    source = "/creator/knowledgebases/kb/" + kb
    for headers in (owner, member):
        assert client.get(original, headers=headers).json()["access_level"] == "shared"
        assert client.put(f"/creator/assistant/update_assistant/{aid}", headers=headers, json={}).status_code == 403
        assert client.put(visibility, headers=headers, json={"user_emails": []}).status_code == 403
        assert client.post(f"/creator/assistant/{aid}/tests/scenarios", headers=headers, json={}).status_code == 403
        assert client.delete(f"/creator/assistant/delete_assistant/{aid}", headers=headers).status_code == 403
        assert client.patch(source, headers=headers, json={}).status_code == 403
        assert client.delete(source, headers=headers).status_code == 403
        assert client.post(source + "/plugin-ingest-base", headers=headers, json={}).status_code == 403
        assert client.delete(source + "/files/file", headers=headers).status_code == 403
    assert client.put(visibility, headers=personal, json={"user_emails": []}).status_code == 200
    assert client.get(original, headers=member).status_code == 404
    assert db.get_assistant_by_id(aid).owner == creator["email"]


def test_only_team_owner_shares_under_host_and_personal_restrictions(place):
    team, owner, member = pair(place)
    db, client = place["db"], place["client"]
    aid = create(place, member)
    root = "/creator/lamb/assistant-sharing"
    share = root + f"/shares/{aid}"
    recipient = place["people"]["member"][0]
    target = {"user_emails": [recipient["email"]]}
    assert client.get(root + "/check-permission", headers=member).json()["can_share"] is False
    assert client.get(root + "/organization-users", headers=member).status_code == 403
    assert client.put(share, headers=member, json=target).status_code == 403
    assert client.put(share, headers=owner, json=target).status_code == 200
    assert db.is_assistant_shared_with_user(aid, recipient["id"])
    outsider, admin_elsewhere = place["people"]["stranger"]
    for headers in (owner, admin_elsewhere):
        result = client.put(share, headers=headers, json={"user_emails": [outsider["email"]]})
        assert result.status_code == 403, result.text
    assert db.is_assistant_shared_with_user(aid, recipient["id"])
    assert not db.is_assistant_shared_with_user(aid, outsider["id"])
    with teams.connection(db, write=True) as (c, p):
        saved = c.execute(f"SELECT user_config FROM {p}Creator_users WHERE id=?", (recipient["id"],)).fetchone()[0]
        c.execute(f"UPDATE {p}Creator_users SET user_config=? WHERE id=?",
                  (json.dumps({"can_share": False}), recipient["id"]))
    try:
        assert client.put(share, headers=owner, json=target).status_code == 403
        assert client.get(root + "/check-permission", headers=owner).json()["can_share"] is False
    finally:
        with teams.connection(db, write=True) as (c, p):
            c.execute(f"UPDATE {p}Creator_users SET user_config=? WHERE id=?", (saved, recipient["id"]))


def test_workspace_expires_and_revocation_checks_repeat_on_every_request(place, monkeypatch):
    _, owner, member = pair(place)
    db, client = place["db"], place["client"]
    url = "/creator/teams/session"
    stranger = place["people"]["stranger"][0]["id"]
    with teams.connection(db, write=True) as (c, p):
        c.execute(f"UPDATE {p}Creator_users SET enabled=0 WHERE id=?", (stranger,))
        rows = c.execute(f"SELECT digest FROM {p}team_sessions WHERE creator_user_id=?", (stranger,)).fetchall()
        assert all(len(r[0]) == 64 and r[0] not in member["Authorization"] for r in rows)
    try:
        assert client.get(url, headers=member).status_code == 401
        assert client.get(url, headers=owner).status_code == 200
    finally:
        with teams.connection(db, write=True) as (c, p):
            c.execute(f"UPDATE {p}Creator_users SET enabled=1 WHERE id=?", (stranger,))
    stamp = teams.now()
    monkeypatch.setattr(teams, "now", lambda: stamp + 14401)
    assert client.get(url, headers=owner).status_code == 401
    assert client.get(url, headers=member).status_code == 401


def test_admin_support_cannot_turn_a_takeover_into_independent_team_access(place):
    from lamb.auth_context import AuthContext

    owner = place["people"]["member"][0]
    team = make(place, "Support")["team_id"]
    takeover = AuthContext(user=owner, token_payload={"takeover": {"id": "test"}, "exp": teams.now() + 600})
    with pytest.raises(workspace.HTTPException) as error:
        workspace.enter(place["db"], takeover, team)
    assert error.value.status_code == 403


def test_a_team_keeps_collection_storage_private_even_when_the_owner_uses_lamb_sharing(place):
    team, owner, member = pair(place)
    client, db = place["client"], place["db"]
    kb_id = uuid4().hex
    assert db.register_kb(kb_id, "New", team, place["orgs"]["home"], is_shared=False)
    for headers in (owner, member):
        body = {"name": "Field notes", "access_control": "public"}
        assert client.post("/creator/knowledgebases", headers=headers, json=body).status_code == 403
        assert client.patch(f"/creator/knowledgebases/kb/{kb_id}", headers=headers, json=body).status_code == 403
    assert not db.get_kb_registry_entry(kb_id)["is_shared"]
