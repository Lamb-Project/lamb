"""A limit in USD works, or LAMB says that it cannot."""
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


def test_a_limit_needs_the_price_of_the_model(costs):
    db, aid, client, model = costs
    model("new-model")
    refused = limit(client, aid, 5)
    assert refused.status_code == 409 and "new-model" in refused.json()["detail"]
    assert shown(client, aid)["quota_enabled"] is False and shown(client, aid)["price_known"] is False
    # No limit, and switching a limit off, need no price.
    assert limit(client, aid, None).status_code == limit(client, aid, None, False).status_code == 200

    price = {"provider": "openai", "model": "new-model", "input_per_1m": 2, "output_per_1m": 10}
    for wrong in ({"input_per_1m": -1}, {"provider": "elsewhere"}, {"model": ""}):
        assert client.put("/model-price", json={**price, **wrong}).status_code == 422
    assert client.put("/model-price", json=price).status_code == 200
    assert limit(client, aid, 5).status_code == 200
    db.log_token_usage(aid, 1, "new-model", "openai", CALL)
    assert shown(client, aid)["cost_usd"] == 3 and db.check_assistant_quota(aid)
    db.log_token_usage(aid, 1, "new-model", "openai", CALL)
    assert not db.check_assistant_quota(aid)


def test_a_new_price_does_not_change_what_was_spent(costs):
    db, aid, client, model = costs
    model("gpt-4o-mini")
    assert limit(client, aid, 100).json()["spend_usd"] == 0
    db.log_token_usage(aid, 1, "gpt-4o-mini", "openai", CALL)
    before = db.get_assistant_cost_usd(aid)
    assert before == pytest.approx(0.21)
    assert client.put("/model-price", json={"provider": "openai", "model": "gpt-4o-mini",
                                            "input_per_1m": 0, "output_per_1m": 0}).status_code == 200
    # The list, the answer to a new limit and the check before a call agree.
    assert limit(client, aid, 0.2).json()["spend_usd"] == shown(client, aid)["cost_usd"] == pytest.approx(before)
    assert shown(client, aid)["quota_exceeded"] and not db.check_assistant_quota(aid)
    # A free model has a price, and spends nothing.
    db.log_token_usage(aid, 1, "gpt-4o-mini", "openai", CALL)
    assert db.get_assistant_cost_usd(aid) == pytest.approx(before)
    assert shown(client, aid)["price_known"] is True


@pytest.mark.parametrize("value", [0, -1])
def test_a_limit_is_a_positive_amount_or_none(costs, value):
    db, aid, client, model = costs
    model("gpt-4o-mini")
    assert limit(client, aid, 0.01).status_code == 200
    assert limit(client, aid, value).status_code == 422
    assert shown(client, aid)["cost_limit_usd"] == 0.01
    assert limit(client, aid, None).status_code == 200
    assert shown(client, aid)["cost_limit_usd"] is None
