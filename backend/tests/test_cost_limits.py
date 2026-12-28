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
    saved = limit(client, aid, 0.2).json()
    assert saved["spend_usd"] == shown(client, aid)["cost_usd"] == pytest.approx(before)
    # A free model spends nothing, so the limit reached before does not stop it.
    assert not saved["quota_exceeded"] and not shown(client, aid)["quota_exceeded"]
    assert not db.check_assistant_quota(aid) and db.check_assistant_quota(aid, free=True)
    db.log_token_usage(aid, 1, "gpt-4o-mini", "openai", CALL)
    assert db.get_assistant_cost_usd(aid) == pytest.approx(before)


def test_an_assistant_that_reached_its_limit_goes_on_with_a_free_model(costs, world):  # noqa: F811
    from fastapi import HTTPException
    from lamb.completions import main
    db, aid, client, model = costs
    offered = {"api_key": "test", "models": ["gpt-4o-mini", "new-model"], "default_model": "gpt-4o-mini"}
    db.update_organization_config(world["org_a"], {"setups": {"default": {"providers": {"openai": offered}}}})
    model("gpt-4o-mini")
    assert limit(client, aid, 0.01).status_code == 200

    def call(name):
        assistant = db.get_assistant_by_id(aid)
        config = {"connector": "openai", "llm": name}
        main._check_quota(aid, assistant, free=main._free(config, assistant.owner))

    call("gpt-4o-mini")
    db.log_token_usage(aid, 1, "gpt-4o-mini", "openai", CALL)
    spent = db.get_assistant_cost_usd(aid)
    call("new-model")
    for stopped in ("gpt-4o-mini", "not-offered"):  # The default model, which has a price, answers for the second.
        with pytest.raises(HTTPException) as refused:
            call(stopped)
        assert refused.value.status_code == 429
    assert shown(client, aid)["quota_exceeded"] and db.get_assistant_cost_usd(aid) == spent
    # An administrator's block stops every model.
    sql(db, f"UPDATE {db.table_prefix}assistant_quota_alerts SET is_blocked=1 WHERE assistant_id=?", aid)
    with pytest.raises(HTTPException):
        call("new-model")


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
