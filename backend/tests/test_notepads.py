"""Notepads have the same organization boundary when listed, read or changed."""
import sqlite3

import pytest

from lamb import notepads
from tests.test_admin_keys import place


def call(place, path="", method="GET", body=None, who="member"):
    return place["client"].request(method, "/creator/notepads" + path,
                                   headers=place["people"][who][1], json=body)


FIRST = {"title": "Equilibrium", "text": "Certain substances dissolve in water."}
SECOND = {"title": "Heat: balance", "text": "Compare the two liquids."}


def make(place, name="Exercises", pages=(FIRST, SECOND), who="member"):
    result = call(place, "", "POST", {"name": name, "pages": list(pages)}, who)
    assert result.status_code == 201, result.text
    assert "no-store" in result.headers["cache-control"]
    return result.json()


def test_order_rename_replacement_and_stale_tabs(place):
    doc = make(place, " Practice ")
    assert doc["name"] == "Practice" and doc["pages"] == [FIRST, SECOND]
    assert doc["revision"] == 1 and not doc["is_shared"] and doc["is_owner"]
    path = "/" + doc["id"]
    edit = {"name": "Revision", "pages": [SECOND, FIRST], "revision": 1}
    result = call(place, path, "PUT", edit)
    assert result.status_code == 200 and result.json()["revision"] == 2, result.text
    assert call(place, path, "PUT", edit).status_code == 409
    assert call(place, path + "/sharing", "PUT", {"revision": 1, "is_shared": True}).status_code == 409
    assert call(place, path + "?revision=1", "DELETE").status_code == 409
    assert call(place, path).json()["pages"] == [SECOND, FIRST]
    edit.update(pages=[{**SECOND, "text": "Look again."}], revision=2)
    assert call(place, path, "PUT", edit).json()["page_count"] == 1
    assert call(place, path, "DELETE").status_code == 422
    assert call(place, path + "?revision=3", "DELETE").status_code == 204
    assert call(place, path).status_code == 404


def test_private_even_from_administrators_and_read_only_within_the_organization(place):
    path = "/" + make(place)["id"]
    for who in ("orgadmin", "stranger", "system"):
        assert call(place, path, who=who).status_code == 404
    share = {"revision": 1, "is_shared": True}
    result = call(place, path + "/sharing", "PUT", share)
    assert result.status_code == 200, result.text
    shared = call(place, path, who="orgadmin").json()
    assert shared["is_shared"] and not shared["is_owner"] and shared["pages"] == [FIRST, SECOND]
    assert call(place, path, who="stranger").status_code == 404
    assert call(place, path, "PUT", {"name": "No", "pages": [], "revision": 2}, "orgadmin").status_code == 403
    assert call(place, path + "/sharing", "PUT", share, "orgadmin").status_code == 403
    assert call(place, path + "?revision=2", "DELETE", who="orgadmin").status_code == 403
    result = call(place, path + "/sharing", "PUT", {"is_shared": False, "revision": 2})
    assert result.status_code == 200 and not result.json()["is_shared"]
    assert call(place, path, who="orgadmin").status_code == 404


def test_permission_is_required_to_grant_but_never_to_withdraw(place, monkeypatch):
    from lamb.services.assistant_sharing_service import AssistantSharingService
    path = "/" + make(place)["id"] + "/sharing"
    assert call(place, path, "PUT", {"revision": 1, "is_shared": True}).status_code == 200
    monkeypatch.setattr(AssistantSharingService, "check_sharing_permission", lambda *args: False)
    assert call(place, path, "PUT", {"revision": 2, "is_shared": False}).status_code == 200
    assert call(place, path, "PUT", {"revision": 3, "is_shared": True}).status_code == 403


def test_paging_totals_and_search_cover_only_permitted_metadata(place):
    mine = [make(place, "Sheet100%" + suffix, [])["id"] for suffix in ("C", "A", "B")]
    peer = make(place, "Sheet100%D", who="orgadmin")
    make(place, "Sheet100%E", who="stranger")
    make(place, "Sheet100x")
    query = "?search=sheet100%25&per_page=2"
    assert call(place, query).json()["total"] == 3
    assert call(place, "/" + peer["id"] + "/sharing", "PUT",
                {"revision": 1, "is_shared": True}, "orgadmin").status_code == 200
    page1, page2 = (call(place, query + f"&page={i}").json() for i in [1, 2])
    assert page1["total"] == page2["total"] == 4
    rows = page1["items"] + page2["items"]
    assert [r["id"] for r in rows] == [mine[1], mine[2], mine[0], peer["id"]]
    assert all("pages" not in r and "owner_id" not in r for r in rows)
    assert page1["limits"]["max_pages"] >= 1
    assert call(place, "?page=0").status_code == 422
    assert call(place, "?per_page=101").status_code == 422


@pytest.mark.parametrize("changes", [
    {"name": " "}, {"owner_id": 1}, {"is_shared": True}, {"pages": [{**FIRST, "number": 2}]},
    {"pages": [{**FIRST, "title": "  012 "}]}, {"pages": [{**FIRST, "title": "{Heat}"}]},
    {"pages": [FIRST, {**FIRST, "title": " equilibrium "}]},
    {"pages": [{**FIRST, "title": "Caf\u00e9"}, {**FIRST, "title": "cafe\u0301"}]},
    {"pages": [{**FIRST, "text": " \n"}]}, {"pages": [{**FIRST, "text": "x"*100_001}]},
])
def test_bad_documents_never_reach_the_database(place, changes):
    assert call(place, "", "POST", {"name": "Invalid", "pages": [], **changes}).status_code == 422


def test_environment_limits_are_checked_on_writes_and_never_erase_documents(place, monkeypatch):
    monkeypatch.setenv("LAMB_NOTEPAD_MAX_PAGE_TOKENS", "2")
    monkeypatch.setenv("LAMB_NOTEPAD_MAX_PAGES", "1")
    page = {"title": "Hello", "text": "Hello world"}
    path = "/" + make(place, pages=[page])["id"]
    assert call(place, path, "PUT", {"name": "Test", "revision": 1, "pages": [page, FIRST]}).status_code == 422
    over = {**page, "text": "Hello world again"}
    assert call(place, path, "PUT", {"name": "Test", "revision": 1, "pages": [over]}).status_code == 422
    monkeypatch.setenv("LAMB_NOTEPAD_MAX_PAGE_TOKENS", "bad")
    assert call(place).status_code == 503
    assert call(place, path).json()["pages"] == [page]


@pytest.mark.parametrize("prefix", ["", "school_"])
def test_repeatable_schema_with_local_prefix(prefix):
    c = sqlite3.connect(":memory:")
    for _ in range(2):
        notepads.create_schema(c, prefix)
    assert c.execute(f"SELECT count(*) FROM {prefix}notepads").fetchone()[0] == 0
