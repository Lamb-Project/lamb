"""Search the complete permitted set before paging owned rubrics and the public gallery."""
from contextlib import closing
from time import perf_counter
from uuid import uuid4

import pytest

from tests.test_admin_keys import place


@pytest.fixture(scope="module")
def collection(place):
    db = place["db"]
    table = db.table_prefix + "rubrics"
    tag = "r" + uuid4().hex[:8]
    member, other, stranger, admin = (place["people"][id][0]["email"] for id in ("member", "orgadmin", "stranger", "system"))
    home = place["orgs"]["home"]
    system = db.get_organization_by_slug("lamb")["id"]
    with closing(db.get_connection()) as c, c:
        sql = f"""INSERT INTO {table}
            (rubric_id, organization_id, owner_email, title, description, rubric_data, is_public,
             is_showcase, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)"""
        c.executemany(sql, (
            (f"{tag}-{i}", home, member, f"{tag} Task {i:05}", "GÈNERE 100%_Real" if not i else None,
             '{"metadata":{"subject":"Geometría","gradeLevel":"Year 2"}}' if i % 4 == 0 else '{}',
             i % 2, 0, i+100, i//2+100)
            for i in range(5000)
        ))
        for i, (org, owner, shared) in enumerate(((home, other, True), (home, other, False),
                                                  (place["orgs"]["other"], stranger, True),
                                                  (system, admin, True), (system, admin, False))):
            c.execute(sql, (f"{tag}-peer{i}", org, owner, f"{tag} Peer {i}", "Gènere", "{}",
                            shared, int(i == 3), 50, 50))
    yield dict(place, tag=tag)
    with closing(db.get_connection()) as c, c:
        c.execute(f"DELETE FROM {table} WHERE rubric_id LIKE ?", (tag + "-%",))


def page(room, view="", **params):
    return room["client"].get(f"/creator/rubrics{view}", params=params, headers=room["people"]["member"][1])


def test_defaults_and_late_match(collection):
    legacy = page(collection).json()
    assert set(legacy) == {"rubrics", "limit", "offset", "total"}
    assert legacy["limit"] == 10 and legacy["total"] == 5000
    assert legacy["rubrics"][0]["title"].endswith("04999")
    found = page(collection, search="gènere 100%_").json()
    assert found["total"] == 1
    assert found["rubrics"][0]["title"].endswith("00000")
    assert found["rubrics"][0]["rubric_data"]["metadata"]["subject"] == "Geometría"
    assert page(collection, search="Task 04999", is_shared=False).json()["total"] == 0
    assert page(collection, search="Task 04999", is_shared=True).json()["total"] == 1


def test_filters_before_offset(collection):
    start = perf_counter()
    result = page(collection, search="Task", subject="GEOMETRÍA", grade_level="year 2", is_shared=False,
                  limit=9, offset=1242, sort_by="name", sort_order="asc", page_info=True).json()
    print("5k rubrics, last filtered page", round(1000 * (perf_counter()-start), 1), "ms")
    assert result["filters_applied"] == {"is_shared": False, "search": "Task", "subject": "GEOMETRÍA",
                                         "grade_level": "year 2"}
    assert result["sort"] == {"field": "name", "order": "asc"}
    assert result["pagination"]["total"] == 1250
    assert [t["title"][-5:] for t in result["data"]] == [f"{i:05}" for i in range(4968, 5000, 4)]
    newest = page(collection, limit=1, is_shared=True, sort_by="created_at").json()["rubrics"]
    assert newest[0]["title"].endswith("04999")


@pytest.mark.parametrize("view,params", [("/public", {}), ("", {"tab": "templates"})])
def test_public_counts_and_scope(collection, view, params):
    tag = collection["tag"]
    legacy = page(collection, view, limit=2, search=tag, **params).json()
    assert legacy["total"] == 2502 and len(legacy["rubrics"]) == 2
    assert legacy["rubrics"][0]["title"] == tag + " Peer 3"
    assert legacy["rubrics"][0]["organization_slug"] == "lamb"
    result = page(collection, view, search=tag+" Peer", page_info=True, is_shared=True,
                  sort_by="name", sort_order="asc", **params).json()
    assert [t["title"] for t in result["data"]] == [tag + " Peer 0", tag + " Peer 3"]
    assert page(collection, view, is_shared=False, **params).json()["total"] == 0


def test_accessible_picker_searches_all_allowed_records_and_deduplicates(collection):
    result = page(collection, "/accessible", search=collection["tag"]+" Task 00001", limit=200).json()
    assert result["total"] == 1
    assert result["rubrics"][0]["title"].endswith("00001")


@pytest.mark.parametrize("params", [{"offset": 2**63}, {"limit": 101}, {"limit": 0}, {"is_shared": "some"},
                                    {"sort_by": "owner"}, {"sort_order": "reverse"}, {"search": "x"*257}])
def test_bad_options(place, params):
    for view in ("", "/public"):
        assert page(place, view, **params).status_code == 422


def test_picker_is_one_searchable_scope_not_two_independent_lists(collection):
    tag = collection["tag"]
    result = page(collection, "/accessible", page_info=True, search=tag, limit=7, offset=4998,
                  sort_by="name", sort_order="asc", selected_id=tag + "-0").json()
    assert result["pagination"]["total"] == 5001
    assert result["pagination"]["has_prev"] and not result["pagination"]["has_next"]
    assert [r["title"][-5:] for r in result["data"]] == ["04997", "04998", "04999"]
    assert result["selected"]["title"].endswith("00000")
    assert result["selected"]["is_mine"] is True and result["selected"]["is_public"] is False
    assert all(r["is_mine"] is True for r in result["data"])
    assert set(result["selected"]) == {"rubric_id", "title", "description", "is_public", "is_mine", "is_showcase"}


def test_picked_rubric_can_be_outside_search_but_never_outside_read_scope(collection):
    tag = collection["tag"]
    for i in range(5):
        result = page(collection, "/accessible", page_info=True, search="gènere 100%_",
                      selected_id=f"{tag}-peer{i}").json()
        assert result["pagination"]["total"] == 1
        assert result["data"][0]["title"].endswith("00000")
        if i == 0:
            assert result["selected"]["is_mine"] is False and result["selected"]["is_public"] is True
        else:
            assert result["selected"] is None
    local = page(collection, "/accessible", search=tag + " Peer").json()
    assert local["total"] == 1
    assert local["rubrics"][0]["is_mine"] is False
    assert local["rubrics"][0]["title"] == tag + " Peer 0"
    private = page(collection, "/accessible", search=tag + " Task 00000").json()
    assert private["rubrics"][0]["is_mine"] is True
    assert private["rubrics"][0]["rubric_data"]["metadata"]["subject"] == "Geometría"


@pytest.mark.parametrize("params", [{"offset": 1}, {"offset": 2**63, "page_info": True},
                                    {"limit": 201}, {"limit": 0}, {"search": "x"*257},
                                    {"sort_by": "owner"}, {"selected_id": "x"*129, "page_info": True}])
def test_picker_rejects_bad_options(collection, params):
    assert page(collection, "/accessible", **params).status_code == 422


@pytest.mark.parametrize("paged", [False, True])
def test_picker_reports_outage_instead_of_claiming_no_rubrics(collection, monkeypatch, paged):
    from lamb.evaluaitor import rubric_service

    def unavailable(*args, **kwargs):
        raise RuntimeError("no storage")

    monkeypatch.setattr(rubric_service, "accessible_rubrics", unavailable)
    response = page(collection, "/accessible", page_info=paged)
    assert response.status_code == 503
    assert "no storage" not in response.text
