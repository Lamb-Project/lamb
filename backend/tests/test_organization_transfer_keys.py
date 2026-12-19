"""What stays behind when the system administrator transfers an organization."""
from types import SimpleNamespace
import time

import pytest

from lamb import access_keys
from tests.test_admin_keys import assistant, place
from tests.test_organization_migration import creator, pair, post, rows


def issue(db, organization, owner, assistants, origin="teacher", *, expires=None):
    key, _ = access_keys.issue(db, origin=origin, organization_id=organization,
                               owner_user_id=owner, assistant_ids=assistants, expires_at=expires)
    return key["id"]


def session(db, organization, owner):
    return access_keys.for_creator(db, SimpleNamespace(
        organization={"id": organization}, user={"id": owner})).id


def test_preview_shows_each_affected_key_once_and_waits_for_revocation(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    owner, address = creator(db, a, "admin")
    ids = [assistant(db, a, address, name, True) for name in ("Geometry", "Writing")]
    expires = int(time.time()) + 600
    keys = [issue(db, a, owner, ids), issue(db, a, owner, ids, "org_admin", expires=expires),
            issue(db, a, place["people"]["system"][0]["id"], ids, "system_admin", expires=expires)]
    managed = session(db, a, owner)
    preview = post(place, src, dst, validate=True).json()
    assert preview["blocking_resources"] == {
        "teacher_keys": 1, "org_admin_keys": 1, "system_admin_keys": 1,
    }
    assert not preview["can_migrate"] and preview["retained_resources"]["access_keys"] == 3
    for delete in (False, True):
        assert post(place, src, dst, delete_source=delete).status_code == 409
        assert db.get_creator_user_by_email(address)["organization_id"] == a
        assert rows(db, "SELECT id FROM {p}assistants WHERE organization_id=? ORDER BY id", a) == [(i,) for i in ids]
        assert access_keys.describe(db, managed)["organization_id"] == a
    for key in keys:
        assert access_keys.describe(db, key)["status"] == "active"
        assert access_keys.revoke(db, key)
    assert post(place, src, dst, delete_source=True).status_code == 409
    assert post(place, src, dst, delete_source=False).status_code == 200
    assert all(access_keys.describe(db, key)["organization_id"] == a for key in keys)
    assert access_keys.describe(db, managed)["organization_id"] == b
    assert session(db, b, owner) == managed


@pytest.mark.parametrize("linked", ["owner", "assistant", "neither"])
def test_keys_stored_in_a_different_organization(place, linked):
    db = place["db"]
    src, dst, a, b = pair(place)
    owner, address = creator(db, a)
    second, elsewhere = creator(db, b)
    local = assistant(db, a, address, "Local", True)
    remote = assistant(db, b, elsewhere, "Remote", True)
    key = issue(db, b, second, [remote])
    # Old moves could leave the owner or a publication in a different organization.
    if linked == "owner":
        rows(db, "UPDATE {p}access_keys SET owner_user_id=? WHERE id=?", owner, key)
    if linked == "assistant":
        rows(db, "UPDATE {p}access_key_assistants SET assistant_id=? WHERE key_id=?", local, key)
    plan = post(place, src, dst, validate=True).json()
    assert plan["blocking_resources"] == ({} if linked == "neither" else {"teacher_keys": 1})
    assert post(place, src, dst).status_code == (200 if linked == "neither" else 409)


def test_managed_session_alone_follows_owner_even_on_retirement(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    owner, _ = creator(db, a)
    managed = session(db, a, owner)
    plan = post(place, src, dst, validate=True).json()
    assert plan["can_migrate"] and "access_keys" not in plan["retained_resources"]
    assert post(place, src, dst, delete_source=True).status_code == 200
    assert not db.get_organization_by_slug(src)
    assert access_keys.describe(db, managed)["organization_id"] == b


def test_old_keys_and_unrelated_sessions_remain_in_source_history(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    owner, address = creator(db, a)
    other, _ = creator(db, b)
    wrong = session(db, a, other)
    expired = issue(db, a, owner, [assistant(db, a, address, "Handbook", True)], expires=int(time.time()) - 1)
    plan = post(place, src, dst, validate=True).json()
    assert plan["can_migrate"] and plan["retained_resources"]["access_keys"] == 2
    assert post(place, src, dst).status_code == 200
    for key in (wrong, expired):
        assert access_keys.describe(db, key)["organization_id"] == a


def test_new_key_after_preview_stops_the_whole_transaction(place, monkeypatch):
    from lamb.database_manager import LambDatabaseManager

    db = place["db"]
    src, dst, a, _ = pair(place)
    owner, address = creator(db, a)
    aid = assistant(db, a, address, "Literature", True)
    managed = session(db, a, owner)
    original = LambDatabaseManager.validate_migration

    def change_after_read(self, source, target):
        result = original(self, source, target)
        assert result["can_migrate"]
        issue(db, a, owner, [aid])
        return result

    monkeypatch.setattr(LambDatabaseManager, "validate_migration", change_after_read)
    assert post(place, src, dst).status_code == 409
    assert db.get_creator_user_by_email(address)["organization_id"] == a
    assert access_keys.describe(db, managed)["organization_id"] == a
    assert rows(db, "SELECT organization_id FROM {p}assistants WHERE id=?", aid) == [(a,)]


@pytest.mark.parametrize("role", ["teacher", "org_admin", "system_admin"])
def test_a_key_started_before_a_move_cannot_be_issued_after_it(place, monkeypatch, role):
    from lamb import auth

    db, client = place["db"], place["client"]
    src, dst, a, b = pair(place)
    db.update_organization_config(a, {"features": {"api_access": True}})
    owner, address = creator(db, a, "admin")
    aid = assistant(db, a, address, "Research", True)
    user = {"Authorization": "Bearer " + auth.create_token({"sub": str(owner), "email": address, "role": "user"})}
    headers = place["people"]["system"][1] if role == "system_admin" else user
    route = "/creator/api-keys" if role == "teacher" else "/creator/admin/org-admin/keys?org=" + src
    original = access_keys.issue

    def complete_transfer(*args, **kwargs):
        assert kwargs["origin"] == role
        assert post(place, src, dst).status_code == 200
        return original(*args, **kwargs)

    monkeypatch.setattr(access_keys, "issue", complete_transfer)
    result = client.post(route, headers=headers,
                         json={"label": "Research", "assistant_ids": [aid], "expires_in_days": 2})
    assert result.status_code == 409 and "api_key" not in result.text
    assert rows(db, "SELECT id FROM {p}access_keys WHERE organization_id=?", a) == []
    assert db.get_creator_user_by_email(address)["organization_id"] == b


def test_a_legacy_transfer_keeps_old_keys_manageable_and_inactive(place):
    from lamb import auth

    db, client = place["db"], place["client"]
    _, _, a, b = pair(place)
    db.update_organization_config(a, {"features": {"api_access": True}})
    uid, email = creator(db, a)
    aid = assistant(db, a, email, "Travel", True)
    headers = {"Authorization": "Bearer " + auth.create_token({"sub": str(uid), "email": email, "role": "user"})}
    made = client.post("/creator/api-keys", headers=headers, json={"assistant_ids": [aid]}).json()
    assert access_keys.from_bearer(db, made["api_key"])
    # Simulate the stored result of an earlier migration, before the active-key check.
    rows(db, "UPDATE {p}Creator_users SET organization_id=? WHERE id=?", b, uid)
    assert access_keys.from_bearer(db, made["api_key"]) is None
    assert client.post("/creator/api-keys", headers=headers, json={}).status_code == 403
    listed = client.get("/creator/api-keys", headers=headers)
    assert listed.status_code == 200 and [k["id"] for k in listed.json()] == [made["id"]]
    result = client.delete(f"/creator/api-keys/{made['id']}", headers=headers)
    assert result.status_code == 204
    assert access_keys.describe(db, made["id"])["status"] == "revoked"
