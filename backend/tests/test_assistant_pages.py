"""Filter before taking a page. An administrator explicitly chooses a wider scope."""
from contextlib import closing
from time import perf_counter

import pytest

from tests.test_admin_keys import place


@pytest.fixture(scope="module")
def collection(place):
    db = place["db"]
    p = db.table_prefix
    who = place["people"]["member"][0]
    with closing(db.get_connection()) as c, c:
        sql = f"""INSERT INTO {p}assistants
                (organization_id, owner, name, description, created_at, updated_at, api_callback)
                VALUES (?,?,?,?,?,?,?)"""
        c.executemany(sql, (
            (who["organization_id"], who["email"], f"Unit {i:05}",
             "GÈNERE 100%_Real" if i == 0 else "ordinary", 100+i, 30000-i, "{}")
            for i in range(10000)
        ))
        oldest = c.execute(f"SELECT id FROM {p}assistants WHERE name='Unit 00000' AND owner=?",
                           (who["email"],)).fetchone()[0]
        other = place["people"]["orgadmin"][0]
        c.execute(sql, (who["organization_id"], other["email"], "Unit administrative", "private", 9, 9, "{}"))
    return dict(place, oldest=oldest)


def listing(room, who="member", **params):
    return room["client"].get("/creator/assistant/get_assistants", params=params, headers=room["people"][who][1])


def test_default_order_old_envelope_and_search_beyond_row_100(collection):
    room = collection
    resp = listing(room)
    assert resp.status_code == 200, resp.text[:220]
    legacy = resp.json()
    assert set(legacy) == {"assistants", "total_count"}
    assert legacy["total_count"] == 10_002
    assert len(legacy["assistants"]) == 10
    assert legacy["assistants"][0]["name"] == "Unit 09999"
    for term in ("%_Real", "ge\u0300nere", "unit 00000"):
        page = listing(room, search=term, page_info=True).json()
        assert page["success"] and page["filters_applied"] == {"search": term}
        assert page["pagination"]["total"] == 1
        assert page["data"][0]["id"] == room["oldest"]
    assert listing(room, search="' OR 1=1 --").json()["total_count"] == 0


@pytest.mark.parametrize("sort_by,direction,first", [
    ("name", "asc", "00010"), ("created_at", "desc", "09989"), ("updated_at", "asc", "09989"),
])
def test_sort_before_window_and_report_filtered_totals(collection, sort_by, direction, first):
    response = listing(collection, sort_by=sort_by, sort_order=direction, status="unpublished",
                       page_info=True, search="UNIT", limit=10, offset=10)
    assert response.status_code == 200, response.text[:200]
    page = response.json()
    assert page["pagination"] == {"total": 10000, "offset": 10, "limit": 10, "page": 2,
                                  "total_pages": 1000, "has_next": True, "has_prev": True}
    assert page["sort"] == {"field": sort_by, "order": direction}
    assert page["data"][0]["name"] == "Unit " + first
    assert len({row["id"] for row in page["data"]}) == 10
    assert all(not row["published"] and row["enabled"] for row in page["data"])


def test_published_only_and_empty_last_page(collection):
    page = listing(collection, status="published", page_info=True).json()
    assert [r["id"] for r in page["data"]] == [collection["assistants"]["published"]]
    empty = listing(collection, search="unit", page_info=True, offset=10000).json()
    assert empty["pagination"]["total"] == 10_000 and not empty["data"]
    assert not empty["pagination"]["has_next"] and empty["pagination"]["has_prev"]


def test_admin_filters_cannot_expand_an_ordinary_or_foreign_session(collection):
    room, people = collection, collection["people"]
    member, local = people["member"][0]["email"], room["orgs"]["home"]
    foreign, away = people["stranger"][0]["email"], room["orgs"]["other"]
    assert listing(room, owner=member).status_code == 403
    assert listing(room, organization_id=local).status_code == 403
    assert listing(room, "orgadmin", owner=member).json()["total_count"] == 10002
    assert listing(room, "orgadmin", organization_id=local).json()["total_count"] == 10003
    assert listing(room, "orgadmin", owner=foreign).json()["total_count"] == 0
    assert listing(room, "orgadmin", organization_id=away).status_code == 403
    assert listing(room, "orgadmin").json()["total_count"] == 1
    assert listing(room, "system", organization_id=away, owner=foreign).json()["total_count"] == 1


@pytest.mark.parametrize("params", [
    {"status": "active"}, {"sort_order": "newest"}, {"sort_by": "name,description"},
    {"offset": -1}, {"offset": 2**65}, {"limit": 101}, {"limit": 0}, {"search": "x"*257},
])
def test_invalid_options_are_rejected_before_querying(collection, params):
    assert listing(collection, **params).status_code == 422


def test_query_plan_and_bounded_result_with_ten_thousand_rows(collection):
    db, owner = collection["db"], collection["people"]["member"][0]["email"]
    p = db.table_prefix
    with closing(db.get_connection()) as c:
        plan = list(c.execute(f"""EXPLAIN QUERY PLAN SELECT id FROM {p}assistants WHERE owner=?
            ORDER BY updated_at DESC, id DESC LIMIT 10""", (owner,)))
        assert any("assistants_owner_updated_at" in row[3] for row in plan), plan
    for term in (None, "Unit 00000", "ordinary"):
        start = perf_counter()
        rows, total = db.get_assistants_by_owner_paginated(owner, 10, 0, search=term, sort_by="updated_at")
        ms = (perf_counter()-start)*1000
        print(f"10k assistants, {'unfiltered' if not term else 'filtered'}, {len(rows)}/{total}, {ms:.1f} ms")
        assert len(rows) == min(total, 10)
