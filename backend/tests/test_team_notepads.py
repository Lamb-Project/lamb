"""An invited member edits pages but cannot open them to the organization."""
import pytest
from fastapi import HTTPException

from creator_interface.team_access import authorize
from tests.test_admin_keys import place
from tests.test_team_workspace import pair
from tests.test_teams import call


def test_team_notepad_operations_honor_membership_and_role(place):
    team, owner, member = pair(place)
    db = place["db"]
    params = {"notepad_id": "b" * 32}

    def check(headers, action):
        return authorize(db, headers["Authorization"].removeprefix("Bearer "), action, params)

    for headers in [member, owner]:
        for op in ("GET /notepads", "POST /notepads", "GET /notepads/{notepad_id}",
                   "PUT /notepads/{notepad_id}", "DELETE /notepads/{notepad_id}"):
            assert check(headers, op).user["id"] == team

    share = "PUT /notepads/{notepad_id}/sharing"
    assert check(owner, share).team["role"] == "owner"
    with pytest.raises(HTTPException) as denied:
        check(member, share)
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException):
        check(owner, "GET /notepads/admin")
    mid = check(member, "GET /notepads").team["member_id"]
    assert call(place, f"/{team}/members/{mid}", method="DELETE").status_code == 204
    with pytest.raises(HTTPException):
        check(member, "GET /notepads")
