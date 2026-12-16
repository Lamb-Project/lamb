"""A signed-in owner edits a single file through the configured service."""
from unittest.mock import patch
from uuid import uuid4
import json

import httpx
import pytest

from creator_interface import knowledges_router
from tests.test_admin_keys import place
from tests.test_team_workspace import pair


def register(place, owner):
    kid = 10_000_000 + uuid4().int % 1_000_000_000
    assert place["db"].register_kb(str(kid), "Books", owner, place["orgs"]["home"], is_shared=True)
    return kid


def edit(place, headers, kid, who, *, body=None, status=200, result=None, rebuild=False):
    seen = []
    def handle(request):
        seen.append(request)
        assert request.headers["authorization"] == "Bearer internal-only"
        if request.method == "GET":
            return httpx.Response(200, json={"owner": str(who), "id": kid, "apikey": "private-key"})
        return httpx.Response(status, json=result or {"collection_id": kid, "file_id": 45, "chunks": 2,
                                                     "citation": "New", "apikey": "private-key"})
    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    cfg = {"url": "http://kb.invalid/", "token": "internal-only"}
    with patch.object(knowledges_router.kb_server_manager, "_get_kb_config_for_user", return_value=cfg), \
         patch("creator_interface.kb_file_edits.httpx.AsyncClient", return_value=client):
        method, action = ("POST", "rebuild") if rebuild else ("PATCH", "metadata")
        response = place["client"].request(method, f"/creator/knowledgebases/kb/{kid}/files/45/{action}",
            headers=headers, json=body or {"citation": "New", "expected_citation": "Old"})
    assert "private-key" not in response.text and "internal-only" not in response.text
    return response, seen


def test_citation_only_reaches_the_configured_collection_and_file(place):
    user, headers = place["people"]["member"]
    kid = register(place, user["id"])
    response, seen = edit(place, headers, kid, user["id"])
    assert response.status_code == 200 and response.json()["chunks"] == 2, response.text
    assert [(r.method, r.url.path) for r in seen] == [
        ("GET", f"/collections/{kid}"), ("PATCH", f"/collections/{kid}/files/45/metadata")]
    assert json.loads(seen[1].content) == {"citation": "New", "expected_citation": "Old"}
    for person in ("stranger", "orgadmin"):
        denied, seen = edit(place, place["people"][person][1], kid, user["id"])
        assert denied.status_code in (403, 404) and not seen
    wrong, seen = edit(place, headers, kid, 0)
    assert wrong.status_code == 403 and len(seen) == 1
    for extra in ("owner", "source", "moodle_provenance", "plugin_params", "file_url"):
        bad, seen = edit(place, headers, kid, user["id"], body={"citation": "New", extra: "untrusted"})
        assert bad.status_code == 422 and not seen


def test_team_author_can_edit_only_an_owned_copy(place):
    team, owner, member = pair(place)
    kid = register(place, team)
    for headers in (owner, member):
        response, seen = edit(place, headers, kid, team)
        assert response.status_code == 200, response.text
        assert len(seen) == 2
    shared = register(place, place["people"]["member"][0]["id"])
    denied, seen = edit(place, member, shared, team)
    assert denied.status_code in (403, 404) and not seen


@pytest.mark.parametrize("upstream,expected", [(409, 409), (404, 404), (405, 404), (500, 502), (200, 502)])
def test_bad_version_upstream_error_or_wrong_response_is_not_success(place, upstream, expected):
    user, headers = place["people"]["member"]
    kid = register(place, user["id"])
    response, _ = edit(place, headers, kid, user["id"], status=upstream,
                       result={"collection_id": kid, "file_id": 90, "chunks": 2,
                               "citation": "New", "detail": "private-key"})
    assert response.status_code == expected


def test_owner_and_team_rebuild_under_current_identity_with_no_extra_options(place):
    team, owner, member = pair(place)
    kid = register(place, team)
    options = dict(chunk_size=512, chunk_overlap=20, expected_revision="2026-12-14T12:00:00",
                   splitter_type="RecursiveCharacterTextSplitter")
    for headers in owner, member:
        r, seen = edit(place, headers, kid, team, body=options, rebuild=True,
                       result={"file_id": 45, "document_count": 8, "credential": "private-key"})
        assert r.status_code == 200 and r.json() == {"file_id": 45, "document_count": 8}
        assert seen[-1].method == "POST" and json.loads(seen[-1].content) == options
        assert seen[-1].url.path == f"/collections/{kid}/files/45/rebuild"
    r, seen = edit(place, place["people"]["stranger"][1], kid, team, body=options, rebuild=True)
    assert r.status_code in (403, 404) and not seen
    r, seen = edit(place, member, kid, 0, body=options, rebuild=True)
    assert r.status_code == 403 and len(seen) == 1
    for extra in ({"file_path": "ignored"}, {"chunk_overlap": 512}, {"plugin_name": "url_ingest"},
                  {"collection_id": 999}, {"splitter_type": "Unknown"}, {"chunk_size": "512"}):
        r, seen = edit(place, member, kid, team, body={**options, **extra}, rebuild=True)
        assert r.status_code == 422 and not seen
    r, _ = edit(place, owner, kid, team, body=options, rebuild=True, result={"file_id": 20, "document_count": 8})
    assert r.status_code == 502
