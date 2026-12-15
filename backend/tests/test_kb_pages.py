"""Bounded owned KB pages. The authenticated Creator determines the KB owner."""
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest

from creator_interface import knowledges_router
from tests.test_admin_keys import place


ROUTE = "/creator/knowledgebases/list"


def collection(room, **values):
    return {"id": 10000000 + uuid4().int % 1000000000, "name": "Biology",
            "creation_date": "2026-01-01T00:00:00", "document_count": 18,
            "owner": str(room["people"]["member"][0]["id"]), **values}


def call(room, result, **params):
    seen = []

    def handle(request):
        seen.append(request)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, int):
            return httpx.Response(result, text="internal-only")
        return httpx.Response(200, json=result)

    config = {"url": "http://kb.invalid/", "token": "directory-credential"}
    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    with patch.object(knowledges_router.kb_server_manager, "_get_kb_config_for_user", return_value=config), \
         patch("creator_interface.kb_pages.httpx.AsyncClient", return_value=client):
        response = room["client"].get(ROUTE, params=params, headers=room["people"]["member"][1])
    assert len(seen) == 1
    assert seen[0].url.path == "/collections/page"
    assert seen[0].headers["Authorization"] == "Bearer directory-credential"
    assert "directory-credential" not in response.text and "internal-only" not in response.text
    return response, seen[0].url.params


def test_one_query_for_the_signed_in_creator_and_no_credentials(place):
    item = collection(place, embeddings_model={"apikey": "internal-only"})
    response, params = call(place, {"items": [item], "total": 21}, search="Á %_", limit=10, offset=20,
                            sort_by="document_count", sort_order="asc", owner="another")
    assert response.status_code == 200, response.text[:160]
    assert dict(params) == {"owner": item["owner"], "search": "Á %_", "limit": "10", "offset": "20",
                            "sort_by": "document_count", "sort_order": "asc"}
    page = response.json()
    assert page["pagination"]["page"] == 3 and page["pagination"]["total"] == 21
    assert not page["pagination"]["has_next"]
    data = page["data"][0]
    assert data["id"] == str(item["id"]) and data["document_count"] == 18
    assert data["is_owner"] and not data["is_shared"]
    assert data["created_at"] == 1767225600 and "embeddings_model" not in data
    db = place["db"]
    assert db.get_kb_registry_entry(data["id"])["owner_user_id"] == int(item["owner"])
    db.toggle_kb_sharing(data["id"], True)
    again, _ = call(place, {"items": [item], "total": 1})
    assert again.json()["data"][0]["is_shared"] is True


def test_do_not_change_a_conflicting_registration(place):
    first, conflict = collection(place), collection(place)
    db = place["db"]
    db.register_kb(str(conflict["id"]), "Unrelated", place["people"]["stranger"][0]["id"], place["orgs"]["other"])
    response, _ = call(place, {"items": [first, conflict], "total": 2})
    assert response.status_code == 502 and "Biology" not in response.text
    assert db.get_kb_registry_entry(str(first["id"])) is None
    assert db.get_kb_registry_entry(str(conflict["id"]))["organization_id"] == place["orgs"]["other"]


def test_reject_inconsistent_pages_before_discovery(place):
    item = collection(place)
    for result in ({"items": [dict(item, owner="other")], "total": 1},
                   {"items": [item, item], "total": 2}, {"items": [item], "total": 3},
                   {"items": [dict(item, id="bad")], "total": 1}):
        response, _ = call(place, result)
        assert response.status_code == 502 and "Biology" not in response.text
    assert place["db"].get_kb_registry_entry(str(item["id"])) is None


@pytest.mark.parametrize("error,expected", [(404, 503), (422, 503), (500, 502), (httpx.ReadTimeout("late"), 504)])
def test_upstream_errors_are_distinct_from_no_matches(place, error, expected):
    failed, _ = call(place, error)
    assert failed.status_code == expected
    empty, _ = call(place, {"total": 0, "items": []})
    assert empty.json()["pagination"]["total"] == 0


def test_authentication_and_limits_before_upstream_call(place):
    with patch.object(knowledges_router.kb_server_manager, "_get_kb_config_for_user") as config:
        assert place["client"].get(ROUTE).status_code in (401, 403)
        for params in ({"offset": -1}, {"limit": 101}, {"limit": 0}, {"sort_by": "owner"},
                       {"sort_order": "last"}, {"search": "x"*257}):
            assert place["client"].get(ROUTE, params=params, headers=place["people"]["member"][1]).status_code == 422
        config.assert_not_called()
