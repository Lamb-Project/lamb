"""Personal Team membership follows the selected Creator account."""
from uuid import uuid4

import pytest
from fastapi import HTTPException

from lamb.teams import service as teams, workspace
from tests.test_admin_keys import place


def teacher(place, subject, who=None):
    account = place["people"][who][0]["id"] if who else None
    return teams.lms_actor("training.example", subject, "Teacher", user_id=account)


def open_as(db, actor, team):
    return workspace.open_workspace(db, actor, team, until=teams.now()+600)


def test_selecting_a_different_creator_changes_the_personal_teams(place):
    db = place["db"]
    uid = uuid4().hex
    home, other, guest = (teacher(place, uid, who) for who in ("member", "stranger", None))
    for org in place["orgs"].values():
        teams.set_enabled(db, org, True)
    a = teams.create(db, home, "Statistics")
    b = teams.create(db, other, "History")
    for actor, own, away in ((home, a, b), (other, b, a)):
        assert teams.mine(db, actor)["teams"] == [own]
        assert open_as(db, actor, own["team_id"])["team"]["role"] == "owner"
        with pytest.raises(HTTPException) as missing:
            open_as(db, actor, away["team_id"])
        assert missing.value.status_code == 404
    assert teams.mine(db, guest)["teams"] == []


@pytest.mark.parametrize("account", [None, "stranger"])
def test_guest_and_invited_creator_return_through_their_own_memberships(place, account):
    db = place["db"]
    teams.set_enabled(db, place["orgs"]["home"], True)
    owner = teacher(place, uuid4().hex, "member")
    team = teams.create(db, owner, "Sociology")["team_id"]
    subject = uuid4().hex
    actor = teacher(place, subject, account)
    alternate = teacher(place, subject, None if account else "stranger")
    member = teams.join(db, actor, teams.invite(db, owner, team))
    assert teams.mine(db, teacher(place, subject, account))["teams"] == [member]
    assert teams.mine(db, alternate)["teams"] == []
    assert open_as(db, actor, team)["team"]["role"] == "member"
    teams.remove(db, owner, team, member["member_id"])
    code = teams.invite(db, owner, team)
    with pytest.raises(HTTPException) as unavailable:
        teams.join(db, alternate, code)
    assert unavailable.value.status_code == 400
    assert teams.join(db, actor, code)["member_id"] == member["member_id"]


def test_a_workspace_checks_the_membership_account_on_each_read(place):
    db = place["db"]
    teams.set_enabled(db, place["orgs"]["home"], True)
    actor = teacher(place, uuid4().hex, "member")
    row = teams.create(db, actor, "Translation")
    opened = open_as(db, actor, row["team_id"])
    assert workspace.resolve(db, opened["token"]).creator_user_id == actor.user_id
    with teams.connection(db, write=True) as (c, p):
        c.execute(f"UPDATE {p}team_members SET creator_user_id=? WHERE id=?",
                  (place["people"]["stranger"][0]["id"], row["member_id"]))
    with pytest.raises(HTTPException) as expired:
        workspace.resolve(db, opened["token"])
    assert expired.value.status_code == 401


def test_a_team_stops_a_school_move_in_preview_and_before_updating_accounts(place):
    from tests.test_organization_migration import creator, pair, post

    db = place["db"]
    src, dst, home, _ = pair(place)
    owner, address = creator(db, home)
    teams.set_enabled(db, home, True)
    actor = teams.lms_actor("training.example", uuid4().hex, "Instructor", user_id=owner)
    team = teams.create(db, actor, "Geometry")
    preview = post(place, src, dst, validate=True)
    assert preview.status_code == 200 and not preview.json()["can_migrate"]
    assert preview.json()["blocking_resources"]["creator_teams"] == 1
    for delete in (True, False):
        assert post(place, src, dst, delete_source=delete).status_code == 409
        assert db.get_creator_user_by_email(address)["organization_id"] == home
        assert teams.mine(db, actor)["teams"] == [team]
