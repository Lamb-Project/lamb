"""System directory pages use the same scope as /users and redact credentials."""
from contextlib import closing
from time import perf_counter
from uuid import uuid4

import pytest

from tests.test_admin_keys import place


@pytest.fixture(scope="module")
def directory(place):
    db = place["db"]
    tag = uuid4().hex[:8]
    org = db.create_organization(f"directory-{tag}", f"GÈNERE {tag}", config={"features": {}})
    table = db.table_prefix + "Creator_users"
    config = '{"moodle_connection":{"secret":"secret-for-page"},"moodle_connection_generation":3,"view":"grid"}'
    with closing(db.get_connection()) as c, c:
        c.executemany(f"""
            INSERT INTO {table}
                (organization_id, user_name, user_email, user_type, role, enabled, auth_provider,
                 user_config, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (
            (org, "100%_Real" if i == 0 else f"Unit {i:05}", f"unit-{i:05}-{tag}@example.invalid",
             "end_user" if i % 4 == 1 else "creator", "admin" if i % 4 == 2 else "user",
             int(i % 8 != 0), "lti_creator" if i % 4 == 3 else "password", config, 100+i, 100+i)
            for i in range(10000)
        ))
    yield dict(place, org=org, tag=tag)
    with closing(db.get_connection()) as c, c:
        c.execute(f"DELETE FROM {table} WHERE organization_id=?", (org,))


def listed(room, who="system", **query):
    return room["client"].get("/creator/admin/users/list", params=query, headers=room["people"][who][1])


def test_active_counts_leave_out_retired_accounts(place):
    headers, db = place["people"]["system"][1], place["db"]
    user = place["people"]["member"][0]

    def users():
        response = place["client"].get("/creator/admin/system-stats", headers=headers)
        assert response.status_code == 200, response.text[:300]
        return response.json()["users"]

    def change(column, value):
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {db.table_prefix}Creator_users SET {column}=? WHERE id=?", (value, user["id"]))

    before = users()
    try:
        change("user_type", "end_user")
        retired = users()
        assert retired["enabled"] == before["enabled"] - 1
        assert (retired["total"], retired["disabled"]) == (before["total"], before["disabled"])
        change("enabled", 0)
        assert users()["disabled"] == before["disabled"] + 1
    finally:
        change("user_type", "creator")
        change("enabled", 1)


@pytest.mark.parametrize("who", ["member", "orgadmin", "stranger"])
def test_system_admin_only(place, who):
    assert listed(place, who, organization_id=place["orgs"]["home"]).status_code == 403


def test_new_route_leaves_old_export_intact(place):
    old = place["client"].get("/creator/users", headers=place["people"]["system"][1]).json()
    assert set(old) == {"success", "data"}
    result = listed(place).json()
    assert result["pagination"]["total"] == result["unfiltered_total"] == len(old["data"])
    assert [u["id"] for u in result["data"]] == sorted(u["id"] for u in old["data"])[:10]
    for user in result["data"]:
        previous = next(u for u in old["data"] if u["id"] == user["id"])
        for key in ("role", "enabled", "user_type", "name", "email", "auth_provider", "user_config"):
            assert user[key] == previous[key]


def test_creator_filter_before_pagination_with_disabled_accounts(directory):
    start = perf_counter()
    res = listed(directory, organization_id=directory["org"], role="user", user_type="creator",
                 auth_provider="non_lti", enabled=False, limit=9, offset=1242, sort_by="created_at")
    print("directory 10k, combined filters", round(1000 * (perf_counter()-start), 1), "ms")
    assert res.status_code == 200, res.text[:250]
    result = res.json()
    assert result["filters_applied"]["enabled"] is False
    assert result["unfiltered_total"] > 10000
    assert result["pagination"] == {"limit": 9, "offset": 1242, "page": 139, "total_pages": 139,
                                    "total": 1250, "has_prev": True, "has_next": False}
    assert [u["name"] for u in result["data"]] == [f"Unit {i:05}" for i in range(9936, 10000, 8)]
    assert "secret-for-page" not in res.text and "moodle_connection" not in res.text
    assert all(u["user_config"] == {"view": "grid"} and u["organization"]["name"] == "GÈNERE " + directory["tag"]
               for u in result["data"])


@pytest.mark.parametrize("query,expected", [
    ({"role": "admin"}, 2500), ({"user_type": "creator"}, 7500),
    ({"auth_provider": "lti_creator"}, 2500), ({"search": "100%_real"}, 1),
    ({"search": "unit-09999-"}, 1), ({"search": "gènere"}, 10000)])
def test_scope_and_order(directory, query, expected):
    start = perf_counter()
    result = listed(directory, organization_id=directory["org"], sort_by="email", sort_order="desc",
                    **query).json()
    print("directory 10k", query, round(1000 * (perf_counter()-start), 1), "ms")
    assert result["pagination"]["total"] == expected
    assert len(result["data"]) == min(expected, 10)
    emails = [u["email"] for u in result["data"]]
    assert emails == sorted(emails, reverse=True)


@pytest.mark.parametrize("params", [{"offset": -1}, {"limit": 101}, {"limit": 0}, {"role": "owner"},
                                    {"sort_by": "password_hash"}, {"sort_order": "reverse"},
                                    {"organization_id": 2**63}, {"search": "x"*257}])
def test_bad_options(place, params):
    assert listed(place, **params).status_code == 422
