"""People, publications and local limits on the two transfer previews."""
from contextlib import closing
from uuid import uuid4

from lamb import publication_quotas as quotas
from tests.test_admin_keys import assistant, place
from tests.test_creator_move import preview, send
from tests.test_organization_migration import creator, pair, post, rows
from tests.test_teams import make


def set_limit(db, org, owner, limit):
    with closing(db.get_connection()) as conn, conn:
        quotas.set_limit(conn, db.table_prefix, org, owner, limit)


def test_an_override_stays_local_and_only_publications_in_the_destination_count(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    uid, address = creator(db, a)
    set_limit(db, a, uid, 5)
    set_limit(db, b, None, 1)
    first = assistant(db, a, address, "Local", True)
    second = assistant(db, b, address, "Already there", True)
    assistant(db, a, address, "Draft", False)
    before = quotas.profile(db, uid)
    assert before == dict(published_assistants_count=1, max_published_assistants=5, quota_source="user",
                          can_publish=True)
    plan = post(place, src, dst, validate=True).json()
    assert plan["can_migrate"] and plan["retained_resources"]["publication_limits"] == 1
    assert plan["publication_policy"] == {"destination_limit": 1, "source_overrides": 1}
    assert post(place, src, dst, delete_source=True).status_code == 409
    assert post(place, src, dst).status_code == 200
    assert rows(db, "SELECT organization_id,max_published_assistants FROM {p}publication_limits WHERE creator_id=?",
                uid) == [(a, 5)]
    after = quotas.profile(db, uid)
    assert after == dict(published_assistants_count=2, max_published_assistants=1, quota_source="organization",
                         can_publish=False)
    assert all(db.get_publication_by_assistant_id(aid) for aid in (first, second))


def test_a_skipped_publication_does_not_consume_a_destination_slot(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    uid, address = creator(db, a)
    source = assistant(db, a, address, "Overlap", True)
    assistant(db, b, address, "Overlap", False)
    set_limit(db, b, None, 1)
    assert post(place, src, dst, conflict_strategy="skip").status_code == 200
    assert rows(db, "SELECT organization_id FROM {p}assistants WHERE id=?", source) == [(a,)]
    assert quotas.profile(db, uid) == dict(published_assistants_count=0, max_published_assistants=1,
                                           quota_source="organization", can_publish=True)


def test_individual_preview_uses_the_destination_limit_and_requires_confirmation_again(place):
    db = place["db"]
    _, target, a, b = pair(place)
    uid, _ = creator(db, a)
    set_limit(db, b, None, 2)
    first = preview(place, uid, target)
    assert first["can_move"] and first["publication_policy"] == {"destination_limit": 2, "source_overrides": 0}
    set_limit(db, b, None, 0)
    assert send(place, uid, target, first["preview_id"]).status_code == 409
    second = preview(place, uid, target)
    assert second["publication_policy"]["destination_limit"] == 0
    assert send(place, uid, target, second["preview_id"]).status_code == 200
    assert not quotas.profile(db, uid)["can_publish"]


def test_a_team_adds_a_workspace_and_can_own_resources_without_adding_a_person(place):
    client, db = place["client"], place["db"]
    org = place["orgs"]["home"]
    dst = db.get_organization_by_id(place["orgs"]["other"])["slug"]

    def counts():
        reply = client.get("/creator/admin/system-stats", headers=place["people"]["system"][1])
        assert reply.status_code == 200, reply.text
        resources = db.count_organization_resources(org)
        plan = post(place, place["slug"], dst, validate=True).json()
        return reply.json()["users"], resources["users_count"], plan["resources"]["users"]

    initial, people, proposed = counts()
    uid, _ = creator(db, org)
    rows(db, "UPDATE {p}Creator_users SET enabled=0 WHERE id=?", uid)
    after = counts()
    assert after == ({**initial, "total": initial["total"] + 1, "creators": initial["creators"] + 1,
                      "disabled": initial["disabled"] + 1}, people + 1, proposed + 1)
    total = db.count_organization_resources(org)["assistants_count"]
    team = make(place, "Reading " + uuid4().hex[:8])["team_id"]
    assistant(db, org, db.get_creator_user_by_id(team)["user_email"], "Reader", True)
    assert counts() == after
    assert db.count_organization_resources(org)["assistants_count"] == total + 1
    assert quotas.profile(db, team)["published_assistants_count"] == 1
    assert post(place, place["slug"], dst, validate=True).json()["blocking_resources"]["creator_teams"] >= 1


def test_full_transfer_rechecks_the_limits_the_administrator_confirmed(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    uid, _ = creator(db, a)
    set_limit(db, b, None, 4)
    first = post(place, src, dst, validate=True).json()["publication_policy"]
    assert first == {"destination_limit": 4, "source_overrides": 0}
    set_limit(db, b, None, 0)
    assert post(place, src, dst, publication_policy=first).status_code == 409
    updated = post(place, src, dst, validate=True).json()["publication_policy"]
    assert updated == {"destination_limit": 0, "source_overrides": 0}
    set_limit(db, a, uid, 3)
    assert post(place, src, dst, publication_policy=updated).status_code == 409
    assert rows(db, "SELECT organization_id FROM {p}Creator_users WHERE id=?", uid) == [(a,)]
    current = post(place, src, dst, validate=True).json()["publication_policy"]
    assert current == {"destination_limit": 0, "source_overrides": 1}
    assert post(place, src, dst, publication_policy=current).status_code == 200
    assert rows(db, "SELECT organization_id FROM {p}Creator_users WHERE id=?", uid) == [(b,)]
