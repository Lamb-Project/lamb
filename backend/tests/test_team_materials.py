"""Classroom Team membership and the host's organization catalogue have separate audiences."""
import json
from uuid import uuid4

import pytest

from tests.test_admin_keys import place
from tests.test_notepad_pages import metadata
from tests.test_notepads import FIRST, call as pad, make as make_pad
from tests.test_team_guests import handoff, post, ticket
from tests.test_team_workshop import configure, form, instructor, page, study
from tests.test_team_workspace import enter
from tests.test_teams import call, join


@pytest.fixture(scope="module")
def class_group(place):
    uid, team = instructor(place)
    link, owner = configure(place, uid, team)
    _, learner = handoff(study(place, form(page(link, uuid4().hex))))
    code = call(place, f"/{team}/invitation", uid, "POST").json()["code"]
    _, guest = handoff(post(place, ticket(uuid4().hex), team_code=code))
    assert join(place, code, "stranger").status_code == 200
    assert join(place, code, "orgadmin").status_code == 200
    home = enter(place, team, "orgadmin")
    external = enter(place, team, "stranger")
    return team, home, [learner, guest, external]


def read(place, route, headers):
    return place["client"].get("/creator/" + route, headers=headers)


def test_libraries_and_kbs_in_a_workshop(place, class_group, monkeypatch):
    from creator_interface import knowledges_router as kb, library_router as lib

    team, home, visitors = class_group
    db, org = place["db"], place["orgs"]["home"]
    host = place["people"]["member"][0]["id"]
    colleague, ours = uuid4().hex, uuid4().hex
    assert db.create_library(colleague, "Colleagues", host, org)
    assert db.toggle_library_sharing(colleague, True)
    assert db.create_library(ours, "Workshop", team, org)
    number = str(10_000_000 + uuid4().int % 1_000_000)
    assert db.register_kb(number, "Colleagues", host, org, is_shared=True)

    async def offline(*args, **kwargs):
        pytest.fail("A restricted catalogue should not send any request to a server")

    monkeypatch.setattr(kb.kb_server_manager, "is_kb_server_available", offline)
    monkeypatch.setattr(lib._client, "export_library", offline)
    assert colleague in read(place, "libraries", home).text
    for headers in visitors:
        listing = read(place, "libraries", headers)
        assert listing.status_code == 200 and colleague not in listing.text
        assert (ours in listing.text) == (headers != visitors[0])
        assert read(place, "libraries/" + colleague, headers).status_code == 404
        assert read(place, "libraries/" + colleague + "/export", headers).status_code == 404
        assert read(place, "knowledgebases/shared", headers).json() == {"knowledge_bases": []}
        assert read(place, "knowledgebases/kb/" + number, headers).status_code == 404
        response = place["client"].post("/creator/knowledgebases/kb/" + number + "/query",
                                        headers=headers, json={"query": "Statistics"})
        assert response.status_code == 404


def test_notepad_pages_follow_the_same_scope_in_the_prompt_preview(place, class_group):
    _, home, visitors = class_group
    book = make_pad(place, uuid4().hex)
    code = book["id"]
    reply = pad(place, "/" + code + "/sharing", "PUT", {"revision": 1, "is_shared": True})
    assert reply.status_code == 200
    client = place["client"]
    our_book = client.post("/creator/notepads", headers=visitors[0],
                           json={"name": "Workshop exercises", "pages": [FIRST]}).json()["id"]

    def preview(uid, headers):
        return client.post("/creator/assistant/prompt-filters/preview", headers=headers,
                           json={"system_prompt": "Solve {{PAGE:exercises:1}}", "metadata": metadata(uid, False)})

    assert FIRST["text"] in preview(code, home).text
    for headers in visitors:
        listing = read(place, "notepads", headers)
        assert listing.status_code == 200 and code not in listing.text
        assert (our_book in listing.text) == (headers == visitors[0])
        assert read(place, "notepads/" + code, headers).status_code == 404
        assert preview(code, headers).status_code == 404
        if headers == visitors[0]:
            assert FIRST["text"] in preview(our_book, headers).text
        else:
            assert preview(our_book, headers).status_code == 404


def test_organization_templates_and_their_exports_stay_with_the_host(place, class_group):
    _, home, visitors = class_group
    title = "Colleagues " + uuid4().hex
    tid = place["db"].create_prompt_template({
        "name": title, "organization_id": place["orgs"]["home"], "owner_email": place["people"]["member"][0]["email"],
        "system_prompt": "Test", "prompt_template": "Discuss {user_input}", "is_shared": True,
    })
    route = "prompt-templates/"
    assert tid and title in read(place, route + "shared", home).text
    for headers in visitors:
        for query in ("", "?page_info=true"):
            listing = read(place, route + "shared" + query, headers)
            assert listing.status_code == 200
            data = listing.json()
            assert data.get("pagination", data)["total"] == 0 and title not in listing.text
        assert read(place, route + str(tid), headers).status_code == 403
        exported = place["client"].post("/creator/" + route + "export", headers=headers, json={"template_ids": [tid]})
        assert exported.status_code == 404 and title not in exported.text


def test_rubric_picker_and_gallery_respect_the_visiting_person(place, class_group):
    _, home, visitors = class_group
    client = place["client"]
    levels = [{"id": str(x), "score": x, "label": "Score " + str(x), "description": "Skill"} for x in (0, 10)]

    def create(headers):
        data = {"title": "Rubric " + uuid4().hex, "description": "Quality",
                "criteria": json.dumps([{"name": "Clear", "description": "Readable", "weight": 100, "levels": levels}])}
        return client.post("/creator/rubrics", headers=headers, data=data).json()["rubric"]["rubric_id"]

    teacher = place["people"]["member"][1]
    mine, ours = create(teacher), create(visitors[0])
    assert client.put("/creator/rubrics/" + mine + "/visibility", headers=teacher,
                      data={"is_public": "true"}).status_code == 200
    assert mine in read(place, "rubrics/accessible", home).text
    for headers in visitors:
        for route in ("public", "accessible", "accessible?page_info=true&selected_id=" + mine):
            reply = read(place, "rubrics/" + route, headers)
            assert reply.status_code == 200 and mine not in reply.text
            if route.startswith("accessible"):
                assert (ours in reply.text) == (headers == visitors[0])
        assert read(place, "rubrics/" + mine + "/export/json", headers).status_code == 404
        assert read(place, "rubrics/" + ours, headers).status_code == (200 if headers == visitors[0] else 404)
