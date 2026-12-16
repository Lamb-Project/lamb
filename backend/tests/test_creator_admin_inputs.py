"""Direct API callers receive input errors before any recorded admin or provider action."""
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from creator_interface import main
from lamb.aac.approval_controls import validate_decision
from lamb.auth_context import AuthContext, get_auth_context


@pytest.fixture
def admin(monkeypatch):
    context = AuthContext(user={"id": 8, "email": "teacher@test.invalid", "organization_id": 7},
                          token_payload={}, is_system_admin=True)
    db = Mock(table_prefix="Test_")
    db.disable_users_bulk.return_value = {"success": [4], "failed": []}
    db.enable_users_bulk.return_value = {"success": [4], "failed": []}
    cursor = db.get_connection.return_value.cursor.return_value
    cursor.description = [("organization_id",), ("owner_email",)]
    cursor.fetchone.return_value = (7, context.user["email"])
    monkeypatch.setattr("lamb.database_manager.LambDatabaseManager", lambda: db)
    monkeypatch.setattr(main, "LambDatabaseManager", lambda: db)
    app = FastAPI()
    app.include_router(main.router, prefix="/creator")
    app.dependency_overrides[get_auth_context] = lambda: context
    with TestClient(app, headers={"Authorization": "Bearer fixture"}) as cli:
        yield cli, db


@pytest.mark.parametrize("operation", ["disable", "enable"])
@pytest.mark.parametrize("ids", ["4", 3, True, [1.5], [2, False], [9, "bad"], [0], [-4], [2**63]])
def test_reject_invalid_selection_before_any_action(admin, ids, operation):
    client, db = admin
    result = client.post(f"/creator/admin/users/{operation}-bulk", json={"user_ids": ids})
    assert result.status_code == 400
    assert result.headers["X-Lamb-Field"] == "user_ids"
    db.enable_users_bulk.assert_not_called()
    db.disable_users_bulk.assert_not_called()


def test_selection_normalized_before_removing_admin_and_applying_once(admin):
    client, db = admin
    response = client.post("/creator/admin/users/disable-bulk", json={"user_ids": [8, "08", "4", 4, "4"]})
    assert response.status_code == 200
    db.disable_users_bulk.assert_called_once_with([4])
    result = client.post("/creator/admin/users/disable-bulk", json={"user_ids": ["8", 8]})
    assert result.status_code == 400
    assert db.disable_users_bulk.call_count == 1


@pytest.mark.parametrize("bad", [{"activity_name": 7}, {"activity_name": " "}, {},
                                  {"status": "paused"}, {"activity_name": "New", "status": []}])
def test_bad_activity_edit_changes_nothing(admin, bad):
    client, db = admin
    result = client.put("/creator/admin/lti-activities/6", json=bad)
    assert result.status_code == 400
    db.update_lti_activity.assert_not_called()


def test_valid_activity_edit_keeps_other_fields(admin):
    client, db = admin
    result = client.put("/creator/admin/lti-activities/6", json={"status": "disabled"})
    assert result.status_code == 200
    db.update_lti_activity.assert_called_once_with(6, status="disabled")


@pytest.mark.parametrize("method,route,data", [
    ("PUT", "admin/lti-global-config", {"oauth_consumer_key": []}),
    ("PUT", "admin/users/9/update-role", False),
    ("PUT", "admin/users/9/status", 3),
    ("POST", "lti/switch-organization", {"creator_user_id": True}),
    ("POST", "lti/switch-organization", {"creator_user_id": 1.4}),
    ("POST", "rubrics/ai-generate", {"prompt": "  "}),
    ("POST", "rubrics/ai-generate", {"prompt": "Explain", "language": []}),
    ("POST", "aac/sessions", {"moodle_onboarding": "false"}),
    ("POST", "aac/sessions", ["bad"]),
    ("PUT", "aac/sessions/owned/title", {"title": 4}),
    ("POST", "aac/sessions/owned/frontend/action", {"status": "opened", "channel": []}),
])
def test_dynamic_requests_reject_wrong_input_types(admin, method, route, data):
    client, db = admin
    response = client.request(method, "/creator/" + route, json=data)
    assert response.status_code == 400, response.text


def test_invalid_approval_choice_gets_request_error():
    with pytest.raises(HTTPException) as exc:
        validate_decision({}, {"approval": {"action_id": "fixture", "decision": []}})
    assert exc.value.status_code == 400
