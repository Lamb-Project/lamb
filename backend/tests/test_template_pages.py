"""Own and shared template pages honor the current organization before applying filters."""
from contextlib import closing
from time import perf_counter

import pytest

from tests.test_admin_keys import place


@pytest.fixture(scope="module")
def templates(place):
    db = place["db"]
    table = db.table_prefix + "prompt_templates"
    member, other, stranger = (place["people"][id][0]["email"] for id in ("member", "orgadmin", "stranger"))
    home = place["orgs"]["home"]
    with closing(db.get_connection()) as c, c:
        sql = f"""INSERT INTO {table}
            (organization_id, owner_email, name, description, system_prompt, prompt_template, is_shared,
             metadata, created_at, updated_at) VALUES (?,?,?,?,?,?,?, '{{"v":3}}',?,?)"""
        c.executemany(sql, (
            (home, member, f"Notes {i:05}", "GÈNERE 100%_Real" if not i else "general",
             "Voix" if i == 1 else None, "ENLLAÇ" if i == 2 else None,
             i % 2, i+100, 8000-i//2)
            for i in range(5000)
        ))
        for i, (org, owner, shared) in enumerate(((home, other, True), (home, other, False),
                                                  (place["orgs"]["other"], stranger, True),
                                                  (place["orgs"]["other"], member, True))):
            c.execute(sql, (org, owner, f"Peer {i}", "Gènere", "Voix", "Enllaç", shared, 50, 50))
    yield place
    with closing(db.get_connection()) as c, c:
        c.execute(f"DELETE FROM {table} WHERE owner_email IN (?,?,?)", (member, other, stranger))


def page(room, view="list", **params):
    return room["client"].get(f"/creator/prompt-templates/{view}", params=params, headers=room["people"]["member"][1])


def test_legacy_defaults_and_pickers(templates):
    response = page(templates)
    assert response.status_code == 200, response.text[:150]
    legacy = response.json()
    assert set(legacy) == {"templates", "limit", "page", "total"}
    assert legacy["page"] == 1 and legacy["limit"] == 50 and legacy["total"] == 5000
    assert [t["name"] for t in legacy["templates"][:2]] == ["Notes 00001", "Notes 00000"]
    assert legacy["templates"][0]["metadata"] == {"v": 3}
    assert legacy["templates"][0]["is_owner"] is True
    assert len(page(templates, limit=1000).json()["templates"]) == 1000


@pytest.mark.parametrize("search, name", [
    ("  nOtes 04998  ", "Notes 04998"), ("gènere 100%_", "Notes 00000"),
    ("VOIX", "Notes 00001"), ("enllaç", "Notes 00002")])
def test_literal_search_in_four_fields(templates, search, name):
    result = page(templates, search=search, page_info=True).json()
    assert result["pagination"]["total"] == 1
    assert result["data"][0]["name"] == name


def test_filters_before_offset(templates):
    start = perf_counter()
    result = page(templates, search="Notes", is_shared=False, limit=9, offset=2493,
                  sort_by="name", sort_order="asc", page_info=True).json()
    print("5k templates, last filtered page", round(1000 * (perf_counter()-start), 1), "ms")
    assert result["filters_applied"] == {"is_shared": False, "search": "Notes"}
    assert result["sort"] == {"field": "name", "order": "asc"}
    assert result["pagination"]["total"] == 2500
    assert [t["name"] for t in result["data"]] == [f"Notes {i:05}" for i in range(4986, 5000, 2)]
    newest = page(templates, limit=1, is_shared=True, sort_by="created_at").json()["templates"]
    assert newest[0]["name"] == "Notes 04999"


def test_shared_excludes_own_and_other_organizations(templates):
    legacy = page(templates, "shared").json()
    assert legacy["total"] == 1
    assert legacy["templates"][0]["is_owner"] is False
    result = page(templates, "shared", search="gènere", page_info=True, is_shared=True).json()
    assert [t["name"] for t in result["data"]] == ["Peer 0"]
    assert page(templates, "shared", is_shared=False).json()["total"] == 0
    assert page(templates, "list", search="Peer").json()["total"] == 0


@pytest.mark.parametrize("params", [{"offset": -1}, {"limit": 1001}, {"limit": 0}, {"is_shared": "some"},
                                    {"sort_by": "owner"}, {"sort_order": "reverse"}, {"search": "x"*257}])
def test_bad_options(place, params):
    for view in ("list", "shared"):
        assert page(place, view, **params).status_code == 422
