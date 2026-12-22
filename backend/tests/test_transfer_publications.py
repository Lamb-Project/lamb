"""Team ownership and resource counts."""
from uuid import uuid4

from tests.test_admin_keys import assistant, place
from tests.test_organization_migration import creator, post, rows
from tests.test_teams import make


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
    assert post(place, place["slug"], dst, validate=True).json()["blocking_resources"]["creator_teams"] >= 1
