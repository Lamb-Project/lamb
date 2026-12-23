"""A verified instructor keeps Team membership across personal account switches."""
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


def test_switch_keeps_membership_and_does_not_change_the_host(place):
    db = place["db"]
    uid = uuid4().hex
    home, other, guest = (teacher(place, uid, who) for who in ("member", "stranger", None))
    for org in place["orgs"].values():
        teams.set_enabled(db, org, True)
    a = teams.create(db, home, "Statistics")
    b = teams.create(db, other, "History")
    for actor, own, away in ((home, a, b), (other, b, a)):
        assert teams.mine(db, actor)["teams"] == [a, b]
        for expected in (own, away):
            session = workspace.resolve(db, open_as(db, actor, expected["team_id"])["token"])
            assert session.team["member_id"] == expected["member_id"]
            assert session.team["role"] == "owner"
            assert session.organization["id"] == expected["organization_id"]
            assert session.is_host_creator == (expected == own)
            assert session.creator_user_id == actor.user_id
    assert teams.mine(db, guest)["teams"] == []
    assert teams.mine(db, teams.lms_actor("other.example", uid, "Teacher", user_id=home.user_id))["teams"] == []


def test_switch_keeps_one_member_history_and_removal_applies_to_both_accounts(place):
    db = place["db"]
    teams.set_enabled(db, place["orgs"]["home"], True)
    owner = teacher(place, uuid4().hex, "orgadmin")
    team = teams.create(db, owner, "Atlas")["team_id"]
    uid = uuid4().hex
    first, second = (teacher(place, uid, who) for who in ("member", "stranger"))
    code = teams.invite(db, owner, team)
    member = teams.join(db, first, code)
    assert teams.mine(db, second)["teams"] == [member]
    assert teams.join(db, second, code) == member
    sessions = [open_as(db, actor, team)["token"] for actor in (first, second)]
    assert [entry["event"] for entry in teams.history(db, owner, team)
            if entry["member_id"] == member["member_id"]] == ["team.enter", "team.enter", "joined"]
    teams.remove(db, owner, team, member["member_id"])
    for actor, token in zip((first, second), sessions):
        assert teams.mine(db, actor)["teams"] == []
        with pytest.raises(HTTPException) as expired:
            workspace.resolve(db, token)
        assert expired.value.status_code == 401
        with pytest.raises(HTTPException) as refused:
            teams.join(db, actor, code)
        assert refused.value.status_code == 400
    assert teams.join(db, second, teams.invite(db, owner, team)) == member


def test_missing_origin_cannot_link_memberships_across_accounts(place):
    db = place["db"]
    teams.set_enabled(db, place["orgs"]["home"], True)
    uid = uuid4().hex
    a, b = (teams.lms_actor("", uid, "Teacher", user_id=place["people"][who][0]["id"])
            for who in ("member", "stranger"))
    with pytest.raises(HTTPException) as missing:
        teams.create(db, a, "No origin")
    assert missing.value.status_code == 403
    assert teams.mine(db, b)["teams"] == []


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
    assert teams.mine(db, alternate)["teams"] == ([] if account else [member])
    assert open_as(db, actor, team)["team"]["role"] == "member"
    teams.remove(db, owner, team, member["member_id"])
    code = teams.invite(db, owner, team)
    if account:
        with pytest.raises(HTTPException) as unavailable:
            teams.join(db, alternate, code)
        assert unavailable.value.status_code == 400
        assert teams.join(db, actor, code)["member_id"] == member["member_id"]
    else:
        assert teams.join(db, alternate, code)["member_id"] == member["member_id"]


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
