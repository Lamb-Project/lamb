"""On the installed schema one redemption creates a complete member, or nothing."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from uuid import uuid4

import pytest

from lamb import lti_onboarding as onboarding
from lamb.lti_activity_manager import LtiActivityManager
from tests.test_lti_onboarding import ticket


@pytest.fixture
def school():
    import main  # noqa: F401 - install the current schema
    manager = LtiActivityManager()
    db = manager.db_manager
    oid = db.create_organization("onboard-" + uuid4().hex[:12], "Teaching department", config={"features": {}})
    assert oid
    return db, manager, oid


def read(db, query, *params):
    with closing(db.get_connection()) as c:
        return c.execute(query.format(p=db.table_prefix), params).fetchall()


def check_member(db, org, person):
    account = db.get_creator_user_by_lti(org, person)
    assert account["role"] == "user" and account["auth_provider"] == "lti_creator"
    uid = account["id"]
    assert db.get_user_organization_role(uid, org) == "member"
    assert read(db, "SELECT creator_user_id FROM {p}lti_identity_links WHERE lms_user_id=?", person) == [(uid,)]
    assert read(db, "SELECT creator_user_id FROM {p}lti_creator_code_redemptions WHERE creator_user_id=?", uid) == [(uid,)]
    return uid


@pytest.mark.parametrize("table", [
    "Creator_users", "organization_roles", "lti_identity_links", "lti_creator_code_redemptions", "lti_onboarding_attempts",
])
def test_one_failed_step_returns_the_use_and_leaves_no_account_or_claim(school, table):
    db, manager, oid = school
    entry = onboarding.create_code(db, oid, max_uses=1)
    person = "teacher-" + uuid4().hex[:12]
    claims = ticket(person)
    trigger = "interrupt_" + uuid4().hex
    target = {
        "Creator_users": f"NEW.organization_id={oid}",
        "organization_roles": f"NEW.organization_id={oid}",
        "lti_identity_links": f"NEW.lms_user_id='{person}'",
        "lti_creator_code_redemptions": f"NEW.code_id={entry['id']}",
        "lti_onboarding_attempts": f"NEW.launch_id='{claims['lti_launch_id']}' AND NEW.outcome='ok'",
    }[table]
    with closing(db.get_connection()) as c, c:
        c.execute(f"CREATE TRIGGER {trigger} BEFORE INSERT ON {db.table_prefix}{table} WHEN {target} "
                  "BEGIN SELECT RAISE(ABORT, 'synthetic write interruption'); END")
    try:
        result = onboarding.redeem(db, manager, claims, entry["code"])
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"DROP TRIGGER {trigger}")
    assert not result.ok and result.reason == "failed"
    assert onboarding.list_codes(db, oid)[0]["use_count"] == 0
    assert not db.get_creator_user_by_lti(oid, person)
    assert not read(db, "SELECT id FROM {p}organization_roles WHERE organization_id=?", oid)
    assert not read(db, "SELECT id FROM {p}lti_identity_links WHERE lms_user_id=?", person)
    assert not read(db, "SELECT id FROM {p}lti_creator_code_redemptions WHERE code_id=?", entry["id"])
    assert not read(db, "SELECT id FROM {p}lti_onboarding_attempts WHERE launch_id=? AND outcome IN ('ok','claimed')",
                    claims["lti_launch_id"])
    # The first attempt did not finish, so the very same signed launch may retry.
    assert onboarding.redeem(db, manager, claims, entry["code"]).ok
    check_member(db, oid, person)
    assert onboarding.list_codes(db, oid)[0]["use_count"] == 1


@pytest.mark.parametrize("limit,same_teacher,expected", [(None, False, 4), (2, False, 2), (None, True, 1)])
def test_concurrent_instructor_launches_count_new_members_only(school, limit, same_teacher, expected):
    db, manager, oid = school
    entry = onboarding.create_code(db, oid, max_uses=limit)
    barrier = Barrier(4)
    prefix = "class-" + uuid4().hex[:12]
    people = [prefix if same_teacher else prefix + str(n) for n in range(4)]

    def join(person):
        claims = ticket(person)
        barrier.wait(timeout=10)
        return onboarding.redeem(db, manager, claims, entry["code"])

    with ThreadPoolExecutor(max_workers=4) as threads:
        results = list(threads.map(join, people))
    assert sum(result.ok for result in results) == expected
    assert all(r.reason == ("already_member" if same_teacher else "used_up") for r in results if not r.ok)
    ids = {check_member(db, oid, person) for person, result in zip(people, results) if result.ok}
    assert len(ids) == expected
    saved = onboarding.list_codes(db, oid)[0]
    assert saved["use_count"] == expected
    assert saved["status"] == ("active" if limit is None else "used_up")

def test_legacy_creator_membership_and_link_are_idempotent(school):
    db, manager, org = school
    person = "old-" + uuid4().hex[:12]
    email = person + "@school.example"
    uid = db.create_lti_creator_user(org, person, email, "Teacher")
    assert uid and db.create_lti_creator_user(org, person, email, "Teacher") == uid
    assert db.get_user_organization_role(uid, org) == "member"
    link = db.create_lti_identity_link(person, uid, email)
    assert link and db.create_lti_identity_link(person, uid, email) == link
    receipt = onboarding.create_code(db, org)
    # An account from before origins were recorded takes the link once, at no cost to the code.
    first = onboarding.redeem(db, manager, ticket(person), receipt["code"])
    assert first.reason == "ok" and first.creator_user["id"] == uid
    assert onboarding.redeem(db, manager, ticket(person), receipt["code"]).reason == "already_member"
    assert onboarding.list_codes(db, org)[0]["use_count"] == 0
    assert read(db, "SELECT id FROM {p}lti_identity_links WHERE lms_user_id=?", person) == [(link,)]


def test_a_failed_legacy_role_write_leaves_no_user(school):
    db, _, org = school
    person = "old-" + uuid4().hex[:12]
    trigger = "interrupt_" + uuid4().hex
    with closing(db.get_connection()) as c, c:
        c.execute(f"CREATE TRIGGER {trigger} BEFORE INSERT ON {db.table_prefix}organization_roles "
                  f"WHEN NEW.organization_id={org} BEGIN SELECT RAISE(ABORT, 'no role'); END")
    try:
        assert db.create_lti_creator_user(org, person, person + "@school.example", "Teacher") is None
        assert not db.get_creator_user_by_lti(org, person)
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"DROP TRIGGER {trigger}")


def test_one_instructor_can_join_two_organizations_with_independent_codes(school):
    db, manager, org = school
    second = db.create_organization("onboard-" + uuid4().hex[:12], "Other school", config={"features": {}})
    person = "teacher-" + uuid4().hex[:12]
    accounts = []
    for school_id in (org, second):
        entry = onboarding.create_code(db, school_id)
        result = onboarding.redeem(db, manager, ticket(person), entry["code"])
        assert result.ok and result.first_account == (school_id == org)
        user = result.creator_user["id"]
        assert db.get_user_organization_role(user, school_id) == "member"
        assert onboarding.list_codes(db, school_id)[0]["use_count"] == 1
        assert onboarding.redeem(db, manager, ticket(person), entry["code"]).reason == "already_member"
        accounts.append(user)
    assert accounts[0] != accounts[1]
    assert set(read(db, "SELECT creator_user_id FROM {p}lti_identity_links WHERE lms_user_id=?", person)) == {
        (user,) for user in accounts
    }
