"""Limits in USD for an assistant."""
import json
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_access_keys import sql, world  # noqa: F401

CALL = {"prompt_tokens": 1_000_000, "completion_tokens": 100_000, "total_tokens": 1_100_000}


@pytest.fixture
def costs(world, monkeypatch):  # noqa: F811
    from creator_interface import organization_router as router
    db, aid = world["db"], world["a"]["own"]
    prices = sql(db, f"SELECT input_per_1m, output_per_1m, model_name FROM {db.table_prefix}model_pricing")
    monkeypatch.setattr(router, "verify_admin_access", AsyncMock(return_value="admin@example.invalid"))
    monkeypatch.setattr(router, "db_manager", db)
    app = FastAPI()
    app.include_router(router.router)

    def model(name):
        sql(db, f"UPDATE {db.table_prefix}assistants SET api_callback=? WHERE id=?",
            json.dumps({"connector": "openai", "llm": name}), aid)

    with TestClient(app, headers={"Authorization": "Bearer fixture"}) as client:
        yield db, aid, client, model
    for table in ("assistant_usage_totals", "assistant_quota_alerts"):
        sql(db, f"DELETE FROM {db.table_prefix}{table} WHERE assistant_id=?", aid)
    for row in prices:
        sql(db, f"UPDATE {db.table_prefix}model_pricing SET input_per_1m=?, output_per_1m=? WHERE model_name=?", *row)


def limit(client, aid, value, enabled=True):
    return client.put(f"/assistant/{aid}/quota", json={"enabled": enabled, "cost_limit_usd": value})


def shown(client, aid):
    return next(row for row in client.get("/cost-overview").json()["assistants"] if row["id"] == aid)


def test_a_model_without_a_price_has_no_limit(costs):
    db, aid, client, model = costs
    model("new-model")
    assert limit(client, aid, 0.01).status_code == 200
    db.log_token_usage(aid, 1, "new-model", "openai", CALL)
    row = shown(client, aid)
    assert row["total_tokens"] == CALL["total_tokens"] and row["cost_usd"] == 0
    assert not row["quota_exceeded"] and db.check_assistant_quota(aid)


def test_a_new_price_does_not_change_what_was_spent(costs):
    db, aid, client, model = costs
    model("gpt-4o-mini")
    assert limit(client, aid, 100).json()["spend_usd"] == 0
    db.log_token_usage(aid, 1, "gpt-4o-mini", "openai", CALL)
    before = db.get_assistant_cost_usd(aid)
    assert before == pytest.approx(0.21)
    sql(db, f"UPDATE {db.table_prefix}model_pricing SET input_per_1m=0, output_per_1m=0 WHERE model_name=?", "gpt-4o-mini")
    # The list, the answer to a new limit and the check before a call agree.
    assert limit(client, aid, 0.2).json()["spend_usd"] == shown(client, aid)["cost_usd"] == pytest.approx(before)
    assert shown(client, aid)["quota_exceeded"] and not db.check_assistant_quota(aid)
    # A free model spends nothing.
    db.log_token_usage(aid, 1, "gpt-4o-mini", "openai", CALL)
    assert db.get_assistant_cost_usd(aid) == pytest.approx(before)


@pytest.mark.parametrize("value", [0, None])
def test_zero_and_blank_are_unlimited(costs, value):
    db, aid, client, model = costs
    model("gpt-4o-mini")
    assert limit(client, aid, 0.01).status_code == 200
    db.log_token_usage(aid, 1, "gpt-4o-mini", "openai", CALL)
    assert shown(client, aid)["quota_exceeded"] and not db.check_assistant_quota(aid)
    saved = limit(client, aid, value).json()
    row = shown(client, aid)
    assert saved["quota"]["cost_limit_usd"] is None is row["cost_limit_usd"]
    assert not saved["quota_exceeded"] and not row["quota_exceeded"] and db.check_assistant_quota(aid)
    assert limit(client, aid, -1).status_code == 422


def test_a_zero_in_older_data_is_unlimited(costs):
    from types import SimpleNamespace
    from lamb.completions import main
    db, aid, client, model = costs
    model("gpt-4o-mini")
    assert limit(client, aid, 5).status_code == 200
    db.log_token_usage(aid, 1, "gpt-4o-mini", "openai", CALL)
    metadata = json.dumps({"connector": "openai", "llm": "gpt-4o-mini", "quota": {"enabled": True, "cost_limit_usd": 0}})
    sql(db, f"UPDATE {db.table_prefix}assistant_quota_alerts SET quota_limit_usd=0 WHERE assistant_id=?", aid)
    sql(db, f"UPDATE {db.table_prefix}assistants SET api_callback=? WHERE id=?", metadata, aid)
    assert db.check_assistant_quota(aid)
    assert not shown(client, aid)["quota_exceeded"] and shown(client, aid)["cost_limit_usd"] is None
    main._check_quota(aid, SimpleNamespace(metadata=metadata))
