"""After an upgrade the first LTI entry into an organization sets its LMS, and it stays set."""
import sqlite3

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from lamb import activity_access, lms_identity, lms_schema, lti_access, lti_creator_router, lti_router
from lamb.lti13.store import Store
from tests.test_lti_onboarding import FakeDb, ORG_A, ORG_B, client, launch, manager  # noqa: F401
from tests.test_lti_security import CREATOR_URL, STRONG, signed

NORTH, SOUTH = "north.example", "south.example"


@pytest.fixture
def db(tmp_path):
    """Two organizations with accounts and courses made before LAMB recorded origins."""
    db = FakeDb(tmp_path / "lamb.db")
    people = {name: db.create_lti_creator_user(org, number, f"{name}@example.test", name) for name, org, number in (
        ("ana", ORG_A, "1"), ("joan", ORG_A, "2"), ("elsewhere", ORG_B, "1"))}
    with db.get_connection() as c:
        c.execute("INSERT INTO T_organization_roles (organization_id,user_id,role) VALUES (?,?,'admin')",
                  (ORG_A, people["ana"]))
        c.execute("""CREATE TABLE T_lti_activities (id INTEGER PRIMARY KEY, resource_link_id TEXT UNIQUE,
                     organization_id INTEGER, owner_email TEXT, activity_type TEXT, setup_config TEXT,
                     status TEXT DEFAULT 'active', context_id TEXT, context_title TEXT)""")
        activity_access.migrate(c.cursor(), "T_")
        for aid, origin in ((57, ""), (58, "https://" + NORTH)):
            c.execute("""INSERT INTO T_lti_activities (id,resource_link_id,organization_id,owner_email,activity_type,lms_origin)
                         VALUES (?,?,?,'ana@example.test','chat',?)""", (aid, str(aid), ORG_A, origin))
        lms_schema.migrate(c.cursor(), "T_")
        lms_schema.instructor_status(c.cursor(), "T_")
    db.people = people
    return db


@pytest.fixture(autouse=True)
def launches_without_a_signing_time(monkeypatch):
    """The age of a signed launch has its own tests (test_lti_replay)."""
    monkeypatch.setenv("LTI_MAX_LAUNCH_AGE_SECONDS", "0")


def lms_of(db, org=ORG_A):
    return lti_access.organization_lms(db, org)


def enter(db, name, number, aid=57, teaching=True):
    activity = db._one("SELECT * FROM T_lti_activities WHERE id=?", (aid,))
    activity_access.record_launch(db, activity, {"lti_lms_user_id": number, "lti_lms_instance": name,
                                                 "lti_display_name": "Someone"}, instructor=teaching)


def found(db, name, number):
    return [account["id"] for account in lms_identity.accounts(db, name, number)]


@pytest.mark.parametrize("teaching", [True, False])
def test_the_first_entry_sets_the_lms_and_links_accounts_and_activities(db, teaching):
    assert lms_of(db) is None
    enter(db, NORTH, "2" if teaching else "900", teaching=teaching)
    assert lms_of(db) == NORTH and lms_of(db, ORG_B) is None
    # Ana administers the organization and keeps her account, although Joan or a student came first.
    assert found(db, NORTH, "1") == [db.people["ana"]] and found(db, NORTH, "2") == [db.people["joan"]]
    assert not found(db, NORTH, "900")
    assert db._one("SELECT role FROM T_organization_roles WHERE user_id=?", (db.people["ana"],))["role"] == "admin"
    with db.get_connection() as c:
        assert [lms_identity.resolve(c, "T_", NORTH, link) for link in ("57", "58")] == ["57", "58"]
        assert not c.execute("PRAGMA foreign_key_check").fetchall()


def test_it_stays_set(db):
    enter(db, NORTH, "1")
    with pytest.raises(HTTPException) as refused:
        enter(db, SOUTH, "1")
    assert refused.value.status_code == 403
    assert lms_of(db) == NORTH and not found(db, SOUTH, "1")
    assert not lti_access.organization_allowed(db, ORG_A, SOUTH)


def test_a_teacher_may_come_back_through_the_creator_link(db, monkeypatch):
    monkeypatch.setattr(lti_creator_router, "db_manager", db)
    monkeypatch.setattr(db, "get_organization_by_lti_consumer_key", lambda key: dict(
        db.get_organization_by_id(ORG_A), lti_creator={"oauth_consumer_secret": STRONG}), raising=False)
    app = FastAPI()
    app.include_router(lti_creator_router.router, prefix="/v1/lti_creator")
    answer = TestClient(app).post("/v1/lti_creator/launch", follow_redirects=False, data=signed(
        CREATOR_URL, STRONG, roles="Instructor", user_id="1", tool_consumer_instance_guid=NORTH))
    assert answer.status_code == 303 and lms_of(db) == NORTH
    assert lms_of(db, ORG_B) == NORTH  # user 1 has an account there too, and one LMS may serve several organizations


def test_a_teacher_may_come_back_through_a_new_activity(db, client, monkeypatch):
    monkeypatch.setattr(lti_router, "Store", lambda: Store(db))
    answer = launch(client, resource_link_id="new", user_id="2", tool_consumer_instance_guid=NORTH)
    assert answer.status_code == 303 and "/setup?token=" in answer.headers["location"]
    assert lms_of(db) == NORTH and lms_of(db, ORG_B) is None


def test_a_suspended_organization_is_not_entered(db, monkeypatch):
    suspended = dict(db.get_organization_by_id(ORG_A), status="suspended")
    monkeypatch.setattr(db, "get_organization_by_id", lambda org: suspended)
    lms_identity.enter(db, NORTH, "2")
    assert lms_of(db) is None


def test_the_database_itself_refuses_a_global_administrator_with_an_lti_account(db):
    with pytest.raises(sqlite3.IntegrityError, match="global administrator"), db.get_connection() as c:
        c.execute("UPDATE T_Creator_users SET role='admin' WHERE id=?", (db.people["ana"],))
