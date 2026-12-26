"""An unavailable directory or failed save must not silently change a recipient list (#352)."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from uuid import uuid4

import pytest

from lamb.services import assistant_share_store as store
from tests.test_admin_keys import assistant, place as school
from tests.test_teams import make

ROOT = "/creator/lamb/assistant-sharing"


@pytest.fixture
def place(school):
    teacher = school["people"]["member"][0]
    draft = assistant(school["db"], school["orgs"]["home"], teacher["email"], "Shares " + uuid4().hex, False)
    return {**school, "assistants": {"draft": draft}}


def resource(place):
    return ROOT + "/shares/" + str(place["assistants"]["draft"])


def save(place, emails, actor="member", **extra):
    return place["client"].put(resource(place), headers=place["people"][actor][1],
                               json={"user_emails": emails, **extra})


def test_legacy_client_and_admin_preserve_provenance_and_own_grant(place):
    admin, headers = place["people"]["orgadmin"]
    original = save(place, [admin["email"], admin["email"]])
    assert original.status_code == 200 and len(original.json()) == 1
    other = place["client"].get(ROOT + "/organization-users", headers=headers).json()
    assert admin["email"] not in {user["email"] for user in other}
    updated = save(place, [admin["email"]], "orgadmin", expected_user_ids=[admin["id"]])
    assert updated.status_code == 200 and updated.json() == original.json()
    assert save(place, [], expected_user_ids=[True]).status_code == 422
    assert save(place, [], expected_user_ids=[admin["id"]]).json() == []


def test_directory_includes_only_teams_in_the_organization(place):
    team = make(place)["team_id"]
    email = place["db"].get_creator_user_by_id(team)["user_email"]
    for who in ("member", "stranger"):
        response = place["client"].get(ROOT + "/organization-users", headers=place["people"][who][1])
        assert response.status_code == 200
        teams = {user["email"] for user in response.json() if user["user_type"] == "team"}
        assert (email in teams) == (who == "member")
    assert save(place, [email], expected_user_ids=[]).json()[0]["user_id"] == team


def test_stale_dialog_and_unknown_users_do_not_replace_existing_grants(place):
    admin = place["people"]["orgadmin"][0]
    assert save(place, [admin["email"]], expected_user_ids=[]).status_code == 200
    assert save(place, [], expected_user_ids=[]).status_code == 409
    for email in ("unknown@example.invalid", place["people"]["stranger"][0]["email"]):
        assert save(place, [email], expected_user_ids=[admin["id"]]).status_code == 403
    assert place["db"].is_assistant_shared_with_user(place["assistants"]["draft"], admin["id"])


@pytest.mark.parametrize("failure", ["ABORT", "IGNORE"])
def test_failed_removal_rolls_back_addition(place, failure):
    db = place["db"]
    aid = place["assistants"]["draft"]
    admin = place["people"]["orgadmin"][0]
    assert save(place, [admin["email"]]).status_code == 200
    next_recipient = make(place)["team_id"]
    email = db.get_creator_user_by_id(next_recipient)["user_email"]
    action = "RAISE(IGNORE)" if failure == "IGNORE" else "RAISE(ABORT, 'fixture failure')"
    with closing(db.get_connection()) as c, c:
        c.execute(f"""CREATE TRIGGER fixture_{aid} BEFORE DELETE ON {db.table_prefix}assistant_shares
                      WHEN OLD.assistant_id={aid} BEGIN SELECT {action}; END""")
    try:
        result = save(place, [email], expected_user_ids=[admin["id"]])
        assert result.status_code == 500 and "fixture" not in result.text
        assert db.is_assistant_shared_with_user(aid, admin["id"])
        assert not db.is_assistant_shared_with_user(aid, next_recipient)
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"DROP TRIGGER fixture_{aid}")


def test_two_editors_one_commit_and_one_conflict(place):
    db = place["db"]
    aid = place["assistants"]["draft"]
    actor = place["people"]["member"][0]["id"]
    choices = [place["people"]["orgadmin"][0]["id"], make(place)["team_id"]]

    def attempt(uid):
        try:
            return store.replace(db, aid, actor, [uid], by_email=False, expected_user_ids=[])[0]["user_id"]
        except store.SharingConflict:
            return None

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, choices))
    assert results.count(None) == 1
    assert [item["user_id"] for item in store.read(db, aid)] == [uid for uid in results if uid]


def test_unavailable_read_is_not_reported_as_empty(place, monkeypatch):
    def offline(*args):
        raise sqlite3.OperationalError("fixture failure")

    monkeypatch.setattr(store, "_snapshot", offline)
    response = place["client"].get(resource(place), headers=place["people"]["member"][1])
    assert response.status_code == 500 and 'fixture' not in response.text


def test_a_retired_account_keeps_a_share_but_receives_no_new_one(place):
    db, admin = place["db"], place["people"]["orgadmin"][0]
    listed = lambda: {row["email"] for row in place["client"].get(
        ROOT + "/organization-users", headers=place["people"]["member"][1]).json()}

    def kind(value):
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {db.table_prefix}Creator_users SET user_type=? WHERE id=?", (value, admin["id"]))

    assert admin["email"] in listed()
    try:
        kind("end_user")
        assert admin["email"] not in listed()
        assert save(place, [admin["email"]]).status_code == 403
        kind("creator")
        assert save(place, [admin["email"]]).status_code == 200
        kind("end_user")
        kept = save(place, [admin["email"]], expected_user_ids=[admin["id"]])
        assert kept.status_code == 200 and kept.json()[0]["user_id"] == admin["id"]
    finally:
        kind("creator")
