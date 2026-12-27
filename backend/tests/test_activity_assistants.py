"""Changing the assistants of an activity works completely or changes nothing."""
import sqlite3
from uuid import uuid4

import pytest
from fastapi import HTTPException

from lamb.lti_activity_manager import LtiActivityManager
from tests.test_access_keys import sql, world  # noqa: F401


@pytest.fixture
def activity(world):  # noqa: F811
    manager, a = LtiActivityManager(), world["a"]
    row = manager.configure_activity("set-" + uuid4().hex, world["org_a"], [a["own"]],
                                     world["people"]["teacher"]["email"], activity_name="Algebra")
    yield manager, row, a
    sql(manager.db_manager, "DROP TRIGGER IF EXISTS refuse_link")


def ids(manager, row):
    return {item["id"] for item in manager.db_manager.get_activity_assistants(row["id"])}


def refuse(manager, assistant):
    table = f"{manager.db_manager.table_prefix}lti_activity_assistants"
    sql(manager.db_manager, f"""CREATE TRIGGER refuse_link BEFORE INSERT ON {table}
        WHEN NEW.assistant_id={int(assistant)} BEGIN SELECT RAISE(ABORT, 'disk problem'); END""")


def test_a_failed_change_keeps_the_earlier_assistants_and_says_so(activity):
    manager, row, a = activity
    refuse(manager, a["shared"])
    with pytest.raises(HTTPException) as error:
        manager.reconfigure_activity(row, [a["shared"]])
    assert error.value.status_code == 503 and "disk" not in error.value.detail
    assert ids(manager, row) == {a["own"]}


def test_a_new_activity_is_not_left_without_its_assistants(activity):
    manager, row, a = activity
    refuse(manager, a["shared"])
    link = "set-" + uuid4().hex
    assert manager.configure_activity(link, row["organization_id"], [a["own"], a["shared"]], row["owner_email"]) is None
    assert manager.db_manager.get_lti_activity_by_resource_link(link) is None


def test_the_last_of_two_changes_is_the_whole_selection(activity):
    manager, row, a = activity
    assert manager.reconfigure_activity(row, [a["shared"], a["shared"]]) == ([a["shared"]], [a["own"]])
    # The other instructor still sees the first selection on screen.
    assert manager.reconfigure_activity(row, [a["draft"]]) == ([a["draft"]], [a["shared"]])
    assert manager.reconfigure_activity(row, [a["draft"]]) == ([], [])
    assert ids(manager, row) == {a["draft"]}


def test_an_unknown_assistant_is_refused(activity):
    manager, row, a = activity
    with pytest.raises(sqlite3.Error):
        manager.db_manager.set_activity_assistants(row["id"], [a["own"], 99999999])
    assert ids(manager, row) == {a["own"]}
