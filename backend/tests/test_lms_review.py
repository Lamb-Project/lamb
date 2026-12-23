"""After an upgrade the global administrator names each organization's LMS. A launch can only suggest it."""
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lamb import activity_access, lms_identity, lms_review, lms_schema, lti_access, lti_creator_router, lti_router
from lamb.lti13.store import Store
from tests.test_lti_access import legacy_student_client
from tests.test_lti_onboarding import FakeDb, ORG_A, ORG_B, client, launch, manager  # noqa: F401
from tests.test_lti_security import CREATOR_URL, KEY, STRONG, signed

NORTH, SOUTH = "north.example", "south.example"


@pytest.fixture
def db(tmp_path):
    """Two organizations with accounts and courses made before LAMB recorded origins."""
    db = FakeDb(tmp_path / "lamb.db")
    people = {name: db.create_lti_creator_user(org, number, f"{name}@example.test", name) for name, org, number in (
        ("ana", ORG_A, "1"), ("marked-north", ORG_A, "2"), ("marked-south", ORG_A, "3"), ("elsewhere", ORG_B, "1"))}
    with db.get_connection() as c:
        c.execute("INSERT INTO T_organization_roles (organization_id,user_id,role) VALUES (?,?,'admin')",
                  (ORG_A, people["ana"]))
        c.execute("""CREATE TABLE T_lti_activities (id INTEGER PRIMARY KEY, resource_link_id TEXT UNIQUE,
                     organization_id INTEGER, owner_email TEXT, activity_type TEXT, setup_config TEXT)""")
        activity_access.migrate(c.cursor(), "T_")
        for aid, origin in ((57, ""), (58, "https://" + NORTH), (59, SOUTH)):
            c.execute("""INSERT INTO T_lti_activities (id,resource_link_id,organization_id,owner_email,activity_type,lms_origin)
                         VALUES (?,?,?,'ana@example.test','chat',?)""", (aid, str(aid), ORG_A, origin))
        c.execute("""INSERT INTO T_lti_creator_codes (id,organization_id,code_hash,hint,created_at,updated_at)
                     VALUES (1,?,'old','old',1,1)""", (ORG_A,))
        for name, origin in (("marked-north", NORTH), ("marked-south", SOUTH)):
            c.execute("""INSERT INTO T_lti_creator_code_redemptions
                (code_id,creator_user_id,identity_hash,launch_id,protocol,redeemed_at,lms_instance)
                VALUES (1,?,?,?,'1.1',1,?)""", (people[name], name, name, origin))
        lms_schema.migrate(c.cursor(), "T_")
    db.people = people
    return db


@pytest.fixture(autouse=True)
def launches_without_a_signing_time(monkeypatch):
    """The age of a signed launch has its own tests (test_lti_replay)."""
    monkeypatch.setenv("LTI_MAX_LAUNCH_AGE_SECONDS", "0")


def waiting(db, org=ORG_A):
    return next((row for row in lms_review.rows(db) if row["id"] == org), None)


def found(db, name, number):
    return [account["id"] for account in lms_identity.accounts(db, name, number)]


def test_nothing_old_opens_before_the_administrator_answers(db):
    row = waiting(db)
    assert row["pending"] and row["origin"] is None
    assert sorted(row["known"]) == [NORTH, SOUTH]  # the https:// spelling is the same LMS
    for name in (NORTH, SOUTH):
        assert not lti_access.organization_allowed(db, ORG_A, name)
        assert not any(found(db, name, number) for number in "123")


@pytest.mark.parametrize("entry", ["activity", "creator link", "published assistant"])
def test_a_refused_launch_suggests_its_lms_on_every_entry_and_assigns_nothing(db, client, monkeypatch, entry):
    if entry == "activity":
        monkeypatch.setattr(lti_router, "Store", lambda: Store(db))
        send = lambda name: launch(client, resource_link_id="57", roles="Instructor",
                                   tool_consumer_instance_guid=name).status_code
    elif entry == "published assistant":
        send = legacy_student_client(db, monkeypatch, ORG_A)
    else:
        org = dict(db.get_organization_by_id(ORG_A), lti_creator={"oauth_consumer_secret": STRONG})
        monkeypatch.setattr(db, "get_organization_by_lti_consumer_key", lambda key: org, raising=False)
        monkeypatch.setattr(lti_creator_router, "db_manager", db)
        app = FastAPI()
        app.include_router(lti_creator_router.router, prefix="/v1/lti_creator")
        send = lambda name: TestClient(app).post("/v1/lti_creator/launch", data=signed(
            CREATOR_URL, STRONG, roles="Instructor", user_id="1", tool_consumer_instance_guid=name)).status_code
    for name in (SOUTH, NORTH):
        assert send(name) == 403
        assert waiting(db)["last"] == name and waiting(db)["pending"]
        assert not lti_access.organization_allowed(db, ORG_A, name) and not found(db, name, "1")
    assert waiting(db, ORG_B)["last"] is None


def test_an_lms_outside_the_system_list_is_not_even_suggested(db, client, monkeypatch):
    monkeypatch.setenv("LTI_ALLOWED_LMS", NORTH)
    monkeypatch.setattr(lti_router, "Store", lambda: Store(db))
    assert launch(client, resource_link_id="57", tool_consumer_instance_guid=SOUTH).status_code == 403
    assert waiting(db)["last"] is None


def test_the_answer_restores_matching_records_and_lists_the_rest(db):
    lms_review.confirm(db, ORG_A, NORTH)
    # Ana administers the organization and keeps her LTI account.
    assert found(db, NORTH, "1") == [db.people["ana"]] and found(db, NORTH, "2") == [db.people["marked-north"]]
    assert not found(db, NORTH, "3") and not any(found(db, SOUTH, number) for number in "123")
    assert db._one("SELECT role FROM T_organization_roles WHERE user_id=?", (db.people["ana"],))["role"] == "admin"
    with db.get_connection() as c:
        assert [lms_identity.resolve(c, "T_", NORTH, link) for link in ("57", "58", "59")] == ["57", "58", None]
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
    assert {(item["kind"], item["id"]) for item in waiting(db)["excluded"]} == {
        ("creator", db.people["marked-south"]), ("activity", 59)}
    assert not waiting(db)["pending"] and waiting(db, ORG_B)["pending"]
    assert not lti_access.organization_allowed(db, ORG_A, SOUTH)
    with pytest.raises(ValueError, match="fixed"):
        lms_review.confirm(db, ORG_A, SOUTH)


def test_the_same_number_in_two_schools_is_two_people(db):
    lms_review.confirm(db, ORG_A, NORTH)
    lms_review.confirm(db, ORG_B, SOUTH)
    assert found(db, NORTH, "1") == [db.people["ana"]] and found(db, SOUTH, "1") == [db.people["elsewhere"]]


def test_the_database_itself_refuses_a_global_administrator_with_an_lti_account(db):
    with pytest.raises(sqlite3.IntegrityError, match="global administrator"), db.get_connection() as c:
        c.execute("UPDATE T_Creator_users SET role='admin' WHERE id=?", (db.people["ana"],))


@pytest.mark.parametrize("known, last, expected", [
    ([NORTH], None, NORTH), ([NORTH], SOUTH, NORTH), ([], SOUTH, SOUTH), ([], None, None),
    ([NORTH, SOUTH], None, None), ([NORTH, SOUTH], "https://" + SOUTH, "https://" + SOUTH),
    ([NORTH, SOUTH], "third.example", None)])
def test_the_guess_is_the_only_lms_on_record_or_else_the_last_one_refused(known, last, expected):
    assert lms_review.guess(known, last) == expected


def test_a_guess_opens_nothing_and_the_administrator_can_correct_it(db):
    # Nothing on record names the LMS of the second organization. A refused launch does.
    assert waiting(db, ORG_B)["guess"] is None
    lms_review.refused(db, NORTH, org=ORG_B)
    assert waiting(db, ORG_B)["guess"] == NORTH and waiting(db, ORG_B)["pending"]
    assert not found(db, NORTH, "1") and not lti_access.organization_allowed(db, ORG_B, NORTH)
    lms_review.confirm(db, ORG_B, SOUTH)
    assert found(db, SOUTH, "1") == [db.people["elsewhere"]] and not found(db, NORTH, "1")
