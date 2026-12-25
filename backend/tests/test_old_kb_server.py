"""The Knowledge Bases still on the old KB Server: read, ask, share, delete. Nothing else (#792)."""
from uuid import uuid4

import httpx
import pytest

from creator_interface import legacy_knowledge
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from tests.test_admin_keys import place  # noqa: F401

SECRET = "secret-of-the-server"


class Server:
    """The part of the KB Server that LAMB still uses."""

    def __init__(self):
        self.bases, self.files, self.asked, self.fail = {}, {}, [], None
        self.public, self.texts = {}, {}

    def add(self, owner, **more):
        number = 10_000_000 + uuid4().int % 1_000_000_000
        self.bases[number] = {"id": number, "name": "Physics", "description": "Unit 1", "owner": str(owner),
                              "creation_date": "2026-01-01T00:00:00", "embeddings_model": {"apikey": SECRET}, **more}
        self.files[number] = [{
            "id": 3, "original_filename": "notes.md", "status": "completed", "document_count": 4, "file_size": 20,
            "created_at": "2026-01-02T00:00:00.5", "file_url": "/static/notes.md",
            "plugin_params": {"citation": "Notes", "api_key": SECRET}}]
        return str(number)

    def __call__(self, request):
        self.asked.append((request.method, request.url.path))
        assert request.headers["Authorization"] == "Bearer " + SECRET
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail:
            return httpx.Response(self.fail, json={"detail": SECRET})
        if request.url.path.startswith("/static/"):
            content = self.public.get(request.url.path[len("/static/"):])
            return httpx.Response(200, content=content) if content else httpx.Response(404)
        if request.url.path.startswith("/files/"):
            text = self.texts.get(int(request.url.path.split("/")[2]))
            return httpx.Response(200, json={"content": text}) if text else httpx.Response(404)
        parts = request.url.path.strip("/").split("/")[1:]
        if not parts:
            query = request.url.params
            mine = [row for row in self.bases.values() if row["owner"] == query["owner"]]
            start = int(query["skip"])
            return httpx.Response(200, json={"total": len(mine), "items": mine[start:start + int(query["limit"])]})
        number = int(parts[0])
        if number not in self.bases:
            return httpx.Response(404, json={"detail": SECRET})
        if request.method == "DELETE":
            if len(parts) == 1:
                del self.bases[number]
            else:
                self.files[number] = [row for row in self.files[number] if str(row["id"]) != parts[2]]
            return httpx.Response(200, json={})
        if parts[1:] == ["files"]:
            return httpx.Response(200, json=self.files[number])
        if parts[1:] == ["query"]:
            return httpx.Response(200, json={"results": [{"similarity": .9, "data": "Force", "metadata": {}}]})
        return httpx.Response(200, json=self.bases[number])


@pytest.fixture
def old(place, monkeypatch):  # noqa: F811
    server, client = Server(), httpx.AsyncClient
    monkeypatch.setattr(OrganizationConfigResolver, "get_knowledge_base_config",
                        lambda self: {"server_url": "http://kb.test/", "api_token": SECRET})
    monkeypatch.setattr(legacy_knowledge.httpx, "AsyncClient",
                        lambda **options: client(transport=httpx.MockTransport(server), **options))
    return server


def call(place, who, method, route, **body):  # noqa: F811
    response = place["client"].request(method, "/creator/knowledgebases" + route, headers=place["people"][who][1],
                                       **({"json": body} if body else {}))
    assert SECRET not in response.text
    return response


def listed(place, who, which="user"):  # noqa: F811
    found = call(place, who, "GET", "/" + which)
    assert found.status_code == 200, found.text
    return {row["id"]: row for row in found.json()["knowledge_bases"]}, found.json().get("kb_server_available", True)


def test_its_owner_reads_asks_shares_and_deletes_it(place, old):  # noqa: F811
    number = old.add(place["people"]["member"][0]["id"])
    # One from before LAMB kept a registry is found, with its date.
    row = listed(place, "member")[0][number]
    assert (row["name"], row["description"], row["legacy"], row["is_owner"], row["can_modify"]) == (
        "Physics", "Unit 1", True, True, False)
    assert row["created_at"] == 1767225600
    found = call(place, "member", "GET", f"/kb/{number}").json()
    (file,) = found["files"]
    assert (file["filename"], file["citation"], file["file_url"]) == ("notes.md", "Notes", "http://kb.test/static/notes.md")
    asked = call(place, "member", "POST", f"/kb/{number}/query", query_text="Newton", plugin_params={"top_k": 2})
    assert asked.json()["results"][0]["data"] == "Force"

    assert call(place, "colleague", "GET", f"/kb/{number}").status_code == 404
    assert call(place, "member", "PUT", f"/kb/{number}/share", is_shared=True).status_code == 200
    assert listed(place, "colleague", "shared")[0][number]["shared_by"]
    assert call(place, "colleague", "GET", f"/kb/{number}").json()["is_owner"] is False
    assert call(place, "colleague", "POST", f"/kb/{number}/query", query_text="Newton").status_code == 200
    for route in (f"/kb/{number}", f"/kb/{number}/files/3"):
        assert call(place, "colleague", "DELETE", route).status_code == 403
        assert call(place, "stranger", "DELETE", route).status_code == 404
    assert old.files[int(number)]

    assert call(place, "member", "DELETE", f"/kb/{number}/files/3").status_code == 200
    assert call(place, "member", "GET", f"/kb/{number}").json()["files"] == []
    assert call(place, "member", "DELETE", f"/kb/{number}").status_code == 200
    assert not old.bases and number not in listed(place, "member")[0]


def test_nothing_can_be_added_or_changed(place, old):  # noqa: F811
    number = old.add(place["people"]["member"][0]["id"])
    listed(place, "member")
    before = len(old.asked)
    for method, route, body in (("PATCH", "", {"name": "Other"}), ("POST", "/rebuild", {"passage_bytes": 300}),
                                ("POST", "/documents", {"library_id": "x", "item_ids": ["y"]})):
        answer = call(place, "member", method, f"/kb/{number}{route}", **body)
        assert answer.status_code == 409 and "old KB Server" in answer.json()["detail"]
    for method, route in (("POST", "/files"), ("POST", "/plugin-ingest-base"), ("POST", "/plugin-ingest-file"),
                          ("GET", "/ingestion-jobs"), ("POST", "/files/3/rebuild"), ("PATCH", "/files/3/metadata")):
        assert call(place, "member", method, f"/kb/{number}{route}", x=1).status_code in (404, 405)
    assert len(old.asked) == before


def test_one_that_is_gone_there_can_still_be_deleted_here(place, old):  # noqa: F811
    number = old.add(place["people"]["member"][0]["id"])
    listed(place, "member")
    old.bases.clear()
    assert number in listed(place, "member")[0]
    assert call(place, "member", "GET", f"/kb/{number}").status_code == 404
    assert call(place, "member", "DELETE", f"/kb/{number}").status_code == 200
    assert number not in listed(place, "member")[0]


@pytest.mark.parametrize("failure,status", [
    (httpx.ConnectError("private address"), 503), (httpx.ReadTimeout("private"), 504), (401, 502), (500, 502)])
def test_a_server_that_fails_hides_nothing_and_deletes_nothing(place, old, failure, status):  # noqa: F811
    number = old.add(place["people"]["member"][0]["id"])
    listed(place, "member")
    old.fail = failure
    rows, answered = listed(place, "member")
    assert not answered and rows[number]["name"] == "Physics"
    for method, route, body in (("GET", "", {}), ("POST", "/query", {"query_text": "x"}), ("DELETE", "", {})):
        answer = call(place, "member", method, f"/kb/{number}{route}", **body)
        assert answer.status_code == status and "private" not in answer.text
    old.fail = None
    assert number in listed(place, "member")[0]


def test_another_owner_on_the_server_is_refused(place, old):  # noqa: F811
    number = old.add(place["people"]["member"][0]["id"])
    listed(place, "member")
    old.bases[int(number)]["owner"] = "999999"
    for method in ("GET", "DELETE"):
        assert call(place, "member", method, f"/kb/{number}").status_code == 403
    assert int(number) in old.bases


def test_every_page_of_the_server_is_read(place, old, monkeypatch):  # noqa: F811
    monkeypatch.setattr(legacy_knowledge, "PAGE", 2)
    numbers = {old.add(place["people"]["member"][0]["id"]) for _ in range(5)}
    assert numbers <= set(listed(place, "member")[0])


def test_an_installation_without_the_old_server_never_misses_it(place, monkeypatch):  # noqa: F811
    monkeypatch.setattr(OrganizationConfigResolver, "get_knowledge_base_config", lambda self: {})
    monkeypatch.setattr(legacy_knowledge.httpx, "AsyncClient", lambda **options: pytest.fail("No server to ask"))
    for which in ("user", "shared"):
        assert listed(place, "orgadmin", which) == ({}, True)


def test_a_deployment_token_never_follows_an_address_that_an_administrator_chose(place, monkeypatch):  # noqa: F811
    monkeypatch.setenv("LAMB_KB_SERVER", "http://kb:9090")
    monkeypatch.setenv("LAMB_KB_SERVER_TOKEN", SECRET)
    db, org = place["db"], place["orgs"]["home"]
    user = place["people"]["member"][0]
    for address, expected in (("http://kb:9090", {"url": "http://kb:9090", "token": SECRET}),
                              ("http://elsewhere.test", None)):
        db.update_organization_config(org, {"kb_server": {"url": address, "api_key": SECRET}})
        assert legacy_knowledge.connection(user) == expected
