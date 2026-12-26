"""Preserve the installation administrator's cost view during the organization router split."""

from copy import deepcopy
import json
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest


@pytest.fixture
def overview(monkeypatch):
    from creator_interface import organization_router as router

    admin = AsyncMock(return_value="admin@example.invalid")
    usage = Mock(return_value=[])
    monkeypatch.setattr(router, "verify_admin_access", admin)
    monkeypatch.setattr(router.db_manager, "get_all_assistants_with_usage", usage)
    monkeypatch.setattr(router.db_manager, "priced_models", Mock(return_value={("openai", "chosen")}))
    app = FastAPI()
    app.include_router(router.router)
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer fixture"
        yield client, admin, usage


def assistant(key, quota, spent=2.50, thresholds=None):
    return {
        "id": key, "name": f"Lesson {key}", "owner": "teacher@example.invalid",
        "organization_name": "School", "cost_usd": spent,
        "prompt_tokens": 23, "completion_tokens": 9, "total_tokens": 32,
        "api_callback": json.dumps({"connector": "openai", "llm": "chosen", "quota": quota}),
        "thresholds_config": thresholds,
    }


def test_one_result_per_assistant_and_no_extra_fields(overview):
    client, admin, usage = overview
    row = assistant(10, {"enabled": True, "cost_limit_usd": "2.50"}, 2.4999998)
    other = assistant(11, False, 0)
    other.update(prompt_tokens=0, completion_tokens=0, total_tokens=0, organization_name="Other")
    usage.return_value = [row, other]
    before = deepcopy(usage.return_value)
    response = client.get("/cost-overview")
    assert response.status_code == 200
    admin.assert_awaited_once()
    usage.assert_called_once_with()
    body = response.json()
    assert body["count"] == len(body["assistants"]) == 2
    first, second = body["assistants"]
    # Compare against the actual total, before display rounding.
    assert first == {
        "id": 10, "name": "Lesson 10", "owner": "teacher@example.invalid", "organization_name": "School",
        "model_name": "chosen", "provider": "openai",
        "prompt_tokens": 23, "completion_tokens": 9, "total_tokens": 32, "cost_usd": 2.50, "price_known": True,
        "quota_enabled": True, "cost_limit_usd": 2.5, "alert_thresholds": [], "quota_exceeded": False,
    }
    assert second["id"] == 11 and second["organization_name"] == "Other"
    assert second["total_tokens"] == second["cost_usd"] == 0
    assert usage.return_value == before


@pytest.mark.parametrize("quota, enabled, limit, exceeded", [
    (True, True, None, False),
    (False, False, None, False),
    ({}, False, None, False),
    ({"enabled": True, "cost_limit_usd": None}, True, None, False),
    ({"enabled": True, "cost_limit_usd": ""}, True, None, False),
    ({"enabled": True, "cost_limit_usd": "unknown"}, True, None, False),
    ({"enabled": True, "cost_limit_usd": 2.5}, True, 2.5, True),
    ({"enabled": True, "cost_limit_usd": "2"}, True, 2, True),
    ({"enabled": False, "cost_limit_usd": 1.99}, False, 1.99, False),
])
def test_legacy_and_current_quotas(overview, quota, enabled, limit, exceeded):
    client, _, usage = overview
    usage.return_value = [assistant(3, quota)]
    item = client.get("/cost-overview").json()["assistants"][0]
    assert item["quota_enabled"] is enabled
    assert item["cost_limit_usd"] == limit
    assert item["quota_exceeded"] is exceeded


@pytest.mark.parametrize("stored, expected", [
    (None, [65]),
    ("unfinished", [65]),
    (json.dumps([40, 90]), [40, 90]),
    (json.dumps({"alert_percentages": [80]}), [80]),
])
def test_stored_thresholds_then_legacy_fallback(overview, stored, expected):
    client, _, usage = overview
    usage.return_value = [assistant(3, {"alert_thresholds": [65]}, thresholds=stored)]
    item = client.get("/cost-overview").json()["assistants"][0]
    assert item["alert_thresholds"] == expected


@pytest.mark.parametrize("missing", [None, "", "unfinished"])
def test_missing_old_metadata_keeps_the_usage_totals(overview, missing):
    client, _, usage = overview
    usage.return_value = [dict(assistant(3, False), api_callback=missing)]
    item = client.get("/cost-overview").json()["assistants"][0]
    assert item["model_name"] == item["provider"] == ""
    assert item["quota_enabled"] is False
    assert item["total_tokens"] == 32 and item["cost_usd"] == 2.5


@pytest.mark.parametrize("status", [401, 403])
def test_organization_admin_or_expired_session_cannot_read_installation_totals(overview, status):
    client, admin, usage = overview
    admin.side_effect = HTTPException(status, "Installation admin required")
    response = client.get("/cost-overview")
    assert response.status_code == status
    usage.assert_not_called()


def test_no_activity(overview):
    client, _, _ = overview
    assert client.get("/cost-overview").json() == {"assistants": [], "count": 0}


def test_a_failed_usage_call_does_not_return_an_empty_success(overview):
    client, _, usage = overview
    usage.side_effect = RuntimeError("Usage report unavailable")
    response = client.get("/cost-overview")
    assert response.status_code == 500
    assert "assistants" not in response.json()
