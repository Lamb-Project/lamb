"""An organization sees its Teams and current people. The list confers no workspace rights."""
from uuid import uuid4

import pytest

from tests.test_admin_keys import place
from tests.test_team_workspace import enter
from tests.test_teams import call, enable, invite, join, make
from tests import test_team_workshop as workshop

BASE = "/creator/admin/org-admin/teams"


def directory(place, who="orgadmin", team=None, **params):
    path = BASE if team is None else f"{BASE}/{team}/members"
    headers = place["people"][who][1] if isinstance(who, str) else who
    return place["client"].get(path, params=params, headers=headers)


def page(place, *args, **kwargs):
    response = directory(place, *args, **kwargs)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    return response.json()


def test_directory_is_separate_from_membership_and_survives_disabling_creation(place):
    name = "Studio " + uuid4().hex[:8]
    team = make(place, name)["team_id"]
    code = invite(place, team)
    visitor = join(place, code).json()
    enable(place, False)
    row = {"team_id": team, "name": name, "member_count": 2}
    assert page(place, search=name)["data"] == [row]
    assert page(place, "system", org=place["slug"], search=name)["data"] == [row]
    expected = [{"display_name": "member", "role": "owner"}, {"display_name": "stranger", "role": "member"}]
    assert page(place, team=team)["data"] == expected
    assert page(place, "system", team, org=place["slug"])["data"] == expected
    for path in (f"/{team}", f"/{team}/history", f"/{team}/session", f"/{team}/invitation"):
        method = "POST" if path.endswith(("session", "invitation")) else "GET"
        assert call(place, path, "orgadmin", method).status_code == 404
    assert not any(t["team_id"] == team for t in call(place, who="orgadmin").json()["teams"])
    assert call(place, f"/{team}/members/{visitor['member_id']}", method="DELETE").status_code == 204
    assert page(place, team=team)["data"] == expected[:1]
    assert page(place, search=name)["data"][0]["member_count"] == 1


def test_scope_is_the_host_even_when_a_visitor_administers_another_school(place):
    name = "Visiting " + uuid4().hex[:8]
    team = make(place, name)["team_id"]
    assert join(place, invite(place, team)).status_code == 200
    assert page(place, "stranger", search=name)["data"] == []
    assert directory(place, "stranger", team).status_code == 404
    assert directory(place, "system", team).status_code == 404
    workspace = enter(place, team)
    for selected in (None, team):
        assert directory(place, "stranger", selected, org=place["slug"]).status_code == 404
        assert directory(place, "member", selected).status_code == 403
        assert directory(place, workspace, selected).status_code == 403
        assert directory(place, "system", selected, org="missing-" + uuid4().hex).status_code == 404
        assert directory(place, {}, selected).status_code in (401, 403)


def test_course_names_do_not_disclose_identifiers_or_invitation_data(place):
    uid, team = workshop.instructor(place)
    link, ticket = workshop.configure(place, uid, team)
    for student in ("learner-1", "learner-2"):
        workshop.handoff(workshop.study(place, workshop.form(workshop.page(link, student))))
    workshop.page(link, "colleague", instructor=True)
    data = page(place, team=team)
    # Workshop students are not Team members. A second instructor is.
    assert data["pagination"]["total"] == 2
    assert [person["role"] for person in data["data"]] == ["owner", "member"]
    assert data["data"][1] == {"display_name": "Ana", "role": "member"}
    assert all(set(person) == {"display_name", "role"} for person in data["data"])
    assert not any(value in str(data) for value in (uid, "learner-", "colleague", link))


def test_pages_keep_same_named_teams_separate_and_the_owner_first(place):
    name = "Àlgebra %_" + uuid4().hex[:6]
    ids = [make(place, name)["team_id"] for _ in range(2)]
    other = make(place, name.replace("%_", "12"))["team_id"]
    assert join(place, invite(place, ids[1])).status_code == 200
    query = name.lower().replace("à", "a\u0300")
    for offset, team in enumerate(ids):
        result = page(place, limit=1, offset=offset, search=query)
        assert result["pagination"]["total"] == 2
        assert result["data"] == [{"team_id": team, "name": name, "member_count": offset + 1}]
        assert team != other
    for offset, role in enumerate(("owner", "member")):
        result = page(place, team=ids[1], limit=1, offset=offset)
        assert result["pagination"]["total"] == 2
        assert result["data"][0]["role"] == role
    assert page(place, team=ids[1], offset=2)["data"] == []


@pytest.mark.parametrize("bad", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 2**63}])
def test_both_lists_have_bounded_windows(place, bad):
    team = make(place)["team_id"]
    for selected in (None, team):
        assert directory(place, team=selected, **bad).status_code == 422
