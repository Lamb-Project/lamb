"""Only an organization that nobody uses can be deleted. Its people and their work never move on their own."""
from uuid import uuid4

import pytest

from tests.test_admin_keys import assistant, place  # noqa: F401
from tests.test_organization_migration import creator, rows


def delete(place, slug, caller="system"):  # noqa: F811
    return place["client"].delete(f"/creator/admin/organizations/{slug}", headers=place["people"][caller][1])


@pytest.fixture
def school(place):  # noqa: F811
    slug = "gone-" + uuid4().hex[:8]
    return slug, place["db"].create_organization(slug, slug, config={"features": {}})


def test_an_unused_organization_goes_with_its_settings(place, school):  # noqa: F811
    slug, org = school
    from lamb import lti_onboarding
    from lamb.organization_migration import _SETTINGS
    lti_onboarding.create_code(place["db"], org)
    assert rows(place["db"], "SELECT COUNT(*) FROM {p}lti_creator_codes WHERE organization_id=?", org) == [(1,)]
    assert delete(place, slug).status_code == 200
    assert place["db"].get_organization_by_id(org) is None
    for table in _SETTINGS:
        assert rows(place["db"], "SELECT COUNT(*) FROM {p}" + table + " WHERE organization_id=?", org) == [(0,)]


def test_people_and_their_work_stay_where_they_were(place, school):  # noqa: F811
    db, (slug, org) = place["db"], school
    user, address = creator(db, org, "admin")
    aid = assistant(db, org, address, "Seminar", True)
    before = rows(db, "SELECT * FROM {p}Creator_users"), rows(db, "SELECT * FROM {p}assistants")
    refused = delete(place, slug)
    assert refused.status_code == 409
    assert "1 users, 1 assistants" in refused.json()["detail"] and "Move them" not in refused.json()["detail"] and "Nothing was deleted" in refused.json()["detail"]
    assert (rows(db, "SELECT * FROM {p}Creator_users"), rows(db, "SELECT * FROM {p}assistants")) == before
    assert db.get_organization_by_id(org) and db.get_assistant_by_id(aid)
    assert db.get_creator_user_by_id(user)["organization_id"] == org


def test_a_record_that_a_later_table_keeps_also_blocks(place, school):  # noqa: F811
    db, (slug, org) = place["db"], school
    rows(db, "CREATE TABLE IF NOT EXISTS {p}later_module (organization_id INTEGER)")
    rows(db, "INSERT INTO {p}later_module VALUES (?)", org)
    try:
        assert "records of earlier use" in delete(place, slug).json()["detail"]
    finally:
        rows(db, "DROP TABLE {p}later_module")


def test_the_system_organization_stays(place):  # noqa: F811
    slug, = rows(place["db"], "SELECT slug FROM {p}organizations WHERE is_system=1")[0]
    assert delete(place, slug).status_code == 400
