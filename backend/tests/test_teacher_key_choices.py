"""A teacher's selectable API assistants match the live rights of their personal key."""
from contextlib import closing
import time
from uuid import uuid4

import pytest

from lamb import access_keys
from tests.test_admin_keys import assistant, place
from tests.test_teams import make


API = "/creator/api-keys"


@pytest.fixture
def teacher(place):
    db = place["db"]
    user, headers = place["people"]["member"]
    org = place["orgs"]["home"]
    previous = db.get_organization_by_id(org)["config"]

    def enable(value):
        cfg = db.get_organization_by_id(org)["config"]
        db.update_organization_config(org, {**cfg, "features": {**cfg.get("features", {}), "api_access": value}})

    try:
        enable(True)
        yield place["client"], db, org, user["id"], headers, enable
    finally:
        db.update_organization_config(org, previous)


def test_team_ownership_is_separate_from_a_direct_share(place, teacher):
    client, db, org, uid, headers, _ = teacher
    team = make(place, "Methods " + uuid4().hex[:8])["team_id"]
    aid = assistant(db, org, db.get_creator_user_by_id(team)["user_email"], "Methods", True)
    main = place["assistants"]["published"]

    def choices():
        reply = client.get(API + "/assistants", headers=headers)
        assert reply.status_code == 200
        return [r["id"] for r in reply.json()]

    assert aid in [a["id"] for a in db.get_published_assistants_for_org_user(
        org, uid, place["people"]["member"][0]["email"])]
    assert aid not in choices() and main in choices()
    assert client.post(API, headers=headers, json={"assistant_ids": [aid]}).status_code == 400
    assert aid not in client.post(API, headers=headers, json={}).json()["assistant_ids"]
    assert db.share_assistant(aid, uid, team)
    assert choices().count(aid) == 1
    key = client.post(API, headers=headers, json={"assistant_ids": [aid]}).json()
    active = access_keys.from_bearer(db, key["api_key"])
    assert access_keys.assistant_ids(db, active) == {aid}
    assert db.unshare_assistant(aid, uid)
    assert aid not in choices() and not access_keys.assistant_ids(db, active)


def test_disabled_and_unavailable_assistants_are_absent_from_choices(place, teacher, monkeypatch):
    from lamb.completions import image_access

    client, db, org, uid, headers, _ = teacher
    email = place["people"]["member"][0]["email"]
    retired = assistant(db, org, email, "Retired", True)
    unavailable = assistant(db, org, email, "Image", True)
    with closing(db.get_connection()) as conn, conn:
        conn.execute(f"UPDATE {db.table_prefix}assistants SET enabled=0 WHERE id=?", (retired,))
    monkeypatch.setattr(image_access, "blocked_assistants", lambda c, p, ids: {unavailable})
    selected = client.get(API + "/assistants", headers=headers).json()
    chosen = {a["id"] for a in selected}
    assert place["assistants"]["published"] in chosen and not chosen & {retired, unavailable}
    made = client.post(API, headers=headers, json={}).json()
    assert set(made["assistant_ids"]) == chosen
    assert access_keys.assistant_ids(db, access_keys.from_bearer(db, made["api_key"])) == chosen


def test_owner_can_retire_existing_keys_after_issuance_stops(place, teacher):
    client, db, org, uid, headers, enable = teacher
    made = client.post(API, headers=headers, json={"label": "Old app"}).json()
    url = f"{API}/{made['id']}"
    assert access_keys.from_bearer(db, made["api_key"])
    enable(False)
    assert not access_keys.from_bearer(db, made["api_key"])
    assert client.post(API, headers=headers, json={}).status_code == 403
    assert client.get(API + "/assistants", headers=headers).status_code == 403
    listing = client.get(API, headers=headers)
    assert listing.status_code == 200 and made["api_key"] not in listing.text
    assert made["id"] in [key["id"] for key in listing.json()]
    assert client.delete(url, headers=place["people"]["orgadmin"][1]).status_code == 404
    assert client.delete(url, headers=headers).status_code == 204
    assert client.delete(url, headers=headers).status_code == 404
    enable(True)
    assert not access_keys.from_bearer(db, made["api_key"])


def test_personal_key_management_leaves_application_keys_to_the_administrator(place, teacher):
    client, db, org, _, _, _ = teacher
    user, headers = place["people"]["orgadmin"]
    app, _ = access_keys.issue(db, origin="org_admin", organization_id=org,
        owner_user_id=user["id"], assistant_ids=[place["assistants"]["published"]], expires_at=int(time.time())+600)
    assert client.get(API, headers=headers).json() == []
    assert client.delete(f"{API}/{app['id']}", headers=headers).status_code == 404
    assert access_keys.describe(db, app["id"])["status"] == "active"
