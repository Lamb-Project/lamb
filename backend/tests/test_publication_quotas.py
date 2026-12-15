"""An organization pays for its Creators. Count live links, never draft records."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from uuid import uuid4

import pytest

import config
from lamb import publication_quotas
from tests.test_admin_keys import place, assistant


@pytest.fixture
def classroom(place, monkeypatch):
    monkeypatch.setattr(config, "MAX_PUBLISHED_ASSISTANTS", 5)
    user = place["people"]["member"][0]
    db, oid = place["db"], place["orgs"]["home"]
    user_url = f"/creator/admin/users/{user['id']}/quota"
    org_url = f"/creator/admin/organizations/{place['slug']}/quotas"
    with closing(db.get_connection()) as c, c:
        c.execute(f"DELETE FROM {db.table_prefix}publication_limits WHERE organization_id=?", (oid,))
    return dict(**place, oid=oid, member=user, org_url=org_url, user_url=user_url)


def get(room, target, who="orgadmin", params=None):
    return room["client"].get(room[target], headers=room["people"][who][1], params=params)


def set_limit(room, target, value, who="orgadmin"):
    return room["client"].put(room[target], headers=room["people"][who][1], json={"max_published_assistants": value})


def publish(room, aid, state=True, who="member"):
    return room["client"].put(f"/creator/assistant/publish/{aid}", headers=room["people"][who][1],
                              json={"publish_status": state})


def make(room, who="member"):
    owner = room["people"][who][0]
    return assistant(room["db"], owner["organization_id"], owner["email"], "Limit-" + uuid4().hex[:8], False)


def test_user_organization_and_system_precedence_including_zero(classroom):
    room = classroom
    first = get(room, "user_url").json()
    assert first["max_published_assistants"] == 5 and first["quota_source"] == "system"
    assert set_limit(room, "org_url", 9, "system").status_code == 200
    assert get(room, "user_url").json()["quota_source"] == "organization"
    assert set_limit(room, "user_url", 0).status_code == 200
    assert set_limit(room, "org_url", 8).status_code == 200
    me = room["client"].get("/creator/me", headers=room["people"]["member"][1]).json()["data"]
    assert me["max_published_assistants"] == 0 and me["quota_source"] == "user" and not me["can_publish"]
    assert "user_override" not in me and "users" not in me
    assert set_limit(room, "user_url", None).json()["max_published_assistants"] == 8
    assert set_limit(room, "org_url", None).json()["max_published_assistants"] == 5
    assert get(room, "user_url").json()["quota_source"] == "system"


def test_reducing_a_limit_never_removes_live_links_or_blocks_withdrawal(classroom):
    room = classroom
    draft, next_one = make(room), make(room)
    count = get(room, "user_url").json()["published_assistants_count"]
    set_limit(room, "user_url", count + 1)
    assert publish(room, draft).status_code == 200
    denied = publish(room, next_one)
    assert denied.status_code == 403 and "limit" in denied.json()["detail"]
    assert set_limit(room, "org_url", 0).status_code == 200
    assert set_limit(room, "user_url", None).status_code == 200
    assert get(room, "user_url").json()["published_assistants_count"] == count + 1
    assert publish(room, draft).status_code == 200
    assert publish(room, draft, False).status_code == 200
    assert get(room, "user_url").json()["published_assistants_count"] == count
    assert publish(room, draft).status_code == 403


def test_only_live_links_count_and_both_write_paths_check_the_limit(classroom):
    room, db = classroom, classroom["db"]
    aid, uid, owner = make(room), room["member"]["id"], room["member"]["email"]
    before = publication_quotas.profile(db, uid)["published_assistants_count"]
    assert db.publish_assistant(aid, "draft", owner, "draft", "draft", None)
    set_limit(room, "user_url", 0)
    try:
        assert db.update_assistant_publication(aid, "old", "old", "null")
        with pytest.raises(publication_quotas.PublicationLimitReached):
            db.update_assistant_publication(aid, "new", "new", "activate")
        with pytest.raises(publication_quotas.PublicationLimitReached):
            db.publish_assistant(aid, "draft", owner, "new", "new", "activate")
        assert publication_quotas.profile(db, uid)["published_assistants_count"] == before
    finally:
        # The historical string 'null' occupies a unique column across the shared test database.
        assert db.update_assistant_publication(aid, "draft", "draft", None)


def test_two_writers_compete_for_the_last_slot(classroom):
    room = classroom
    ids = [make(room), make(room)]
    before = get(room, "user_url").json()["published_assistants_count"]
    assert set_limit(room, "org_url", before + 1).status_code == 200
    barrier = Barrier(2, timeout=5)

    def try_to_publish(aid):
        barrier.wait()
        return publish(room, aid).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(try_to_publish, ids))
    assert sorted(results) == [200, 403]
    assert get(room, "user_url").json()["published_assistants_count"] == before + 1
    for aid in ids:
        assert publish(room, aid, False).status_code == 200


@pytest.mark.parametrize("who", ["orgadmin", "system"])
def test_admins_are_exempt_but_ownership_is_still_checked(classroom, who, monkeypatch):
    room = classroom
    monkeypatch.setattr(config, "MAX_PUBLISHED_ASSISTANTS", 0)
    set_limit(room, "org_url", 0)
    aid = make(room, who)
    assert publish(room, aid, who=who).status_code == 200
    result = room["client"].get("/creator/me", headers=room["people"][who][1]).json()["data"]
    assert result["can_publish"] is True and result["quota_source"] == "exempt"
    assert result["max_published_assistants"] is None
    assert publish(room, aid, who="member").status_code == (404 if who == "system" else 403)


@pytest.mark.parametrize("target", ["user_url", "org_url"])
def test_cannot_read_or_change_a_foreign_policy_or_write_invalid_limits(classroom, target):
    room = classroom
    for who, denied in (("member", 403), ("stranger", 404)):
        assert get(room, target, who).status_code == denied
        assert set_limit(room, target, 1, who).status_code == denied
    for value in (True, 1.1, -1, "2", 2**40):
        assert set_limit(room, target, value).status_code == 422
    for body in ({}, {"max_published_assistants": 2, "user_id": 1}):
        assert room["client"].put(room[target], headers=room["people"]["orgadmin"][1], json=body).status_code == 422
    assert get(room, "user_url").json()["quota_source"] == "system"


def test_admin_search_is_paged_and_scoped_to_creator_accounts(classroom):
    room = classroom
    data = get(room, "org_url", params={"limit": 1}).json()
    assert data["total"] == 2 and len(data["users"]) == 1
    next_page = get(room, "org_url", params={"limit": 1, "offset": 1}).json()
    assert next_page["users"][0]["id"] != data["users"][0]["id"]
    one = get(room, "org_url", params={"search": "MEMBER-"}).json()
    assert one["total"] == 1 and one["users"][0]["id"] == room["member"]["id"]
    assert get(room, "org_url", params={"search":"stranger"}).json()["users"] == []
    assert get(room, "org_url", params={"search":"%"}).json()["users"] == []


def test_publication_name_collision_keeps_existing_link(classroom):
    room, db = classroom, classroom["db"]
    owner = room["people"]["orgadmin"][0]["email"]
    first, second = make(room, "orgadmin"), make(room, "orgadmin")
    assert db.publish_assistant(first, "one", owner, "one", "one", "shared-link")
    assert db.publish_assistant(second, "two", owner, "two", "two", "shared-link") is False
    assert db.get_published_assistant_by_oauth_consumer("shared-link")["assistant_id"] == first
