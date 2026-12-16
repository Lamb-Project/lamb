"""An organization may grant Gemini to one Creator and revoke it from an existing assistant."""
import asyncio
from contextlib import closing
import json

from fastapi import HTTPException
import pytest

from lamb import access_keys
from lamb.completions import image_access
from lamb.completions.connectors import banana_img
from tests import test_student_uploads as files
from tests.test_student_uploads import place as uploads
from tests.test_gemini_images import space, offline
from tests.test_admin_keys import place, issue
from tests.test_image_settings import org, call, SAVE

USERS = "/creator/admin/org-admin/users"


def change(org, enabled, who="orgadmin", target="member"):
    user = org["people"][target][0]
    return org["client"].put(f"{USERS}/{user['id']}/image-access", headers=org["people"][who][1],
                             params={"org": org["slug"]}, json={"enabled": enabled})


def catalog(org):
    response = org["client"].get("/creator/assistant/capabilities", headers=org["people"]["member"][1])
    assert response.status_code == 200
    return response.json()["connectors"]


@pytest.fixture
def configured(org):
    assert call(org, value=SAVE).status_code == 200
    try:
        yield org
    finally:
        assert change(org, None).status_code == 200


def test_new_catalog_is_opt_in_and_each_creator_can_inherit_or_override(configured):
    org = configured
    assert "banana_img" not in catalog(org)
    assert change(org, True).json() == {"image_access": True}
    assert catalog(org)["banana_img"]["available_llms"] == SAVE["models"]
    assert change(org, False, who="system").json() == {"image_access": False}
    assert "banana_img" not in catalog(org)
    assert call(org, value={**SAVE, "allow_by_default": True}).status_code == 200
    assert "banana_img" not in catalog(org)
    assert change(org, None).json() == {"image_access": None}
    assert "banana_img" in catalog(org)
    assert change(org, True).status_code == 200
    assert call(org, value={**SAVE, "enabled": False}).status_code == 200
    assert "banana_img" not in catalog(org)


def test_user_list_reports_the_current_value_without_credentials(configured):
    org = configured
    assert change(org, True).status_code == 200
    reply = org["client"].get(USERS, headers=org["people"]["orgadmin"][1])
    assert reply.status_code == 200 and SAVE["api_key"] not in reply.text
    user = next(row for row in reply.json() if row["id"] == org["people"]["member"][0]["id"])
    assert user["image_access"] is True and user["image_default"] is False


def test_grant_is_scoped_to_creator_and_organization(configured):
    org = configured
    assert change(org, True, who="member").status_code == 403
    assert change(org, True, who="stranger").status_code == 403
    assert change(org, True, target="stranger").status_code == 404
    assert "banana_img" not in catalog(org)
    uid = org["people"]["member"][0]["id"]
    fake = {image_access.USER_FIELD: {"organization_id": org["orgs"]["home"], "enabled": True}}
    assert org["db"].update_user_config(uid, fake)
    assert "banana_img" not in catalog(org)
    assert change(org, True).status_code == 200
    assert org["db"].update_user_config(uid, {"other": 1})
    assert "banana_img" in catalog(org)
    assert image_access.override(fake, org["orgs"]["other"]) is None


def test_protected_account_and_end_user(configured):
    org = configured
    db, oid = org["db"], org["orgs"]["home"]
    uid = org["people"]["member"][0]["id"]
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {db.table_prefix}Creator_users SET role='admin' WHERE id=?", (uid,))
    try:
        assert change(org, True).status_code == 403
        assert change(org, True, who="system").status_code == 200
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {db.table_prefix}Creator_users SET role='user', user_type='end_user' WHERE id=?", (uid,))
        assert change(org, True, who="system").status_code == 404
        assert not image_access.creator_allowed(db, org["people"]["member"][0]["email"], oid)
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {db.table_prefix}Creator_users SET role='user',user_type='creator' WHERE id=?", (uid,))


def test_application_key_and_creator_writes_follow_the_owners_permission(configured):
    org = configured
    db, aid = org["db"], org["assistants"]["published"]
    row = db.get_assistant_by_id(aid)
    metadata = row.api_callback
    row.api_callback = json.dumps({"connector": "banana_img", "llm": "first"})
    with pytest.raises(HTTPException) as unavailable:
        db.update_assistant(aid, row)
    assert unavailable.value.status_code == 403
    assert change(org, True).status_code == 200
    try:
        assert db.update_assistant(aid, row)
        body = issue(org, "orgadmin", [aid]).json()
        key = access_keys.from_bearer(db, body["api_key"])
        assert access_keys.assistant_ids(db, key) == {aid}
        assert change(org, False).status_code == 200
        assert access_keys.assistant_ids(db, key) == set()
        assert change(org, True).status_code == 200
        assert access_keys.assistant_ids(db, key) == {aid}
    finally:
        row.api_callback = metadata
        assert db.update_assistant(aid, row)


def test_existing_activity_and_chat_survive_revocation_and_reactivation(space, offline):
    db, uid, oid, user = space.db, space.uid, space.org, space.owner
    p = space.place
    client = p["client"]
    api = files.enter(p, "image-grant")
    cid = files.new_chat(p, api)
    first, _ = files.send(p, api, cid, "Draw a leaf")
    assert '"done":true' in first.text.replace(" ", "") and len(offline) == 1
    key = access_keys.for_activity(db, p["activity"]["id"])
    history = f"{api}/history"
    assert space.assistant in access_keys.assistant_ids(db, key)
    image_access.set_access(db, oid, uid, False, False)
    try:
        assert space.assistant not in access_keys.assistant_ids(db, key)
        assert p["blind"] in access_keys.assistant_ids(db, key)
        assert space.assistant not in {a["id"] for a in client.get(history).json()["assistants"]}
        blocked = client.post(f"{api}/chats", headers=files.PAGE, json={"assistant_id": space.assistant})
        assert blocked.status_code in (403, 404)
        with pytest.raises(HTTPException) as denied:
            asyncio.run(banana_img.llm_connect([{"role": "user", "content": "Again"}], assistant_owner=user))
        assert denied.value.status_code == 403 and len(offline) == 1
        image_access.set_access(db, oid, uid, True, False)
        assert space.assistant in access_keys.assistant_ids(db, key)
        chat = client.get(f"{api}/chats/{cid}").json()
        assert len(chat["messages"]) == 2 and "Draw a leaf" in str(chat["messages"][0])
        again, _ = files.send(p, api, cid, "Another leaf")
        assert '"done":true' in again.text.replace(" ", "") and len(offline) == 2
    finally:
        image_access.set_access(db, oid, uid, None, False)
