"""Ollama token counts at the public API, call receipt and organization usage ledger."""
import json

import pytest

from tests.test_access_keys import client, sql, world
from tests.test_ollama_transport import events, local


USAGE = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}


def tally(site):
    p = site.db.table_prefix
    return sql(site.db, f"""SELECT prompt_tokens_total, completion_tokens_total, total_tokens_total, cost_usd_total
                            FROM {p}assistant_usage_totals WHERE assistant_id=?""", site.aid) or [(0, 0, 0, 0)]


def rows(site):
    return sql(site.db, f"""SELECT model_name, provider, usage_data FROM {site.db.table_prefix}usage_logs
                            WHERE assistant_id=? ORDER BY rowid""", site.aid)


def receipt(site):
    return sql(site.db, f"""SELECT outcome, model, provider, prompt_tokens, completion_tokens, total_tokens
                            FROM {site.db.table_prefix}call_log WHERE key_id=? AND kind='chat'""", site.key["id"])


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("stream, include", [(False, None), (True, None), (True, False), (True, True)])
def test_counts_with_and_without_saved_history(local, client, saved, stream, include):
    options = dict(stream=stream)
    if include is not None:
        options["stream_options"] = {"include_usage": include}
    if saved:
        options["conversation_id"] = client.post(
            "/v1/conversations", headers=local.headers, json={"model": local.model}).json()["id"]
    before = len(rows(local))
    start, = tally(local)
    reply = local.send(**options)
    assert reply.status_code == 200 and "Answer" in reply.text
    if not stream:
        assert reply.json().get("usage") == USAGE
    else:
        data = events(reply)
        assert reply.text.rstrip().endswith("data: [DONE]")
        if include:
            assert data[-1]["choices"] == [] and data[-1]["usage"] == USAGE
            assert data[-2]["choices"][0]["finish_reason"] == "stop"
            assert all(item["usage"] is None for item in data[:-1])
            assert len({item["id"] for item in data}) == 1
        else:
            assert not any("usage" in item for item in data)
    assert len(local.http.payloads) == 1
    assert "stream_options" not in local.http.payloads[0]
    assert receipt(local) == [("completed", "fixture", "ollama", 11, 7, 18)]
    row, = rows(local)[before:]
    assert row[:2] == ("fixture", "ollama") and json.loads(row[2]) == USAGE
    assert tally(local) == [(start[0] + 11, start[1] + 7, start[2] + 18, start[3])]


@pytest.mark.parametrize("bad_count", [None, -1, True, 2.5, "17", 2**64])
@pytest.mark.parametrize("stream", [False, True])
def test_unreported_or_malformed_counts_never_create_synthetic_usage(local, bad_count, stream):
    original = local.http.json

    async def reply():
        chunk = await original()
        if bad_count is None:
            del chunk["prompt_eval_count"]
        else:
            chunk["prompt_eval_count"] = bad_count
        return chunk

    local.http.json = reply
    before = rows(local)
    response = local.send(**({"stream": True, "stream_options": {"include_usage": True}} if stream else {}))
    assert "Answer" in response.text and response.status_code == 200
    assert not (events(response)[-1] if stream else response.json()).get("usage")
    assert rows(local) == before
    assert receipt(local) == [("completed", "fixture", "ollama", None, None, None)]


def test_rejected_stream_never_reports_or_books_usage(local):
    local.http.mode = "partial-timeout"
    before = rows(local)
    response = local.send(stream=True, stream_options={"include_usage": True})
    assert events(response)[-1]["error"]["code"] == "provider_timeout"
    assert not any(item.get("usage") for item in events(response))
    assert rows(local) == before
    assert receipt(local) == [("failed", "fixture", "ollama", None, None, None)]


def test_local_statistics_do_not_activate_dollar_quota(local, monkeypatch):
    from lamb.completions import main
    checked = []
    monkeypatch.setattr(main, "_check_quota", lambda *args, **_: checked.append(args))
    assert local.send().status_code == 200
    assert not checked
    assert receipt(local) == [("completed", "fixture", "ollama", 11, 7, 18)]

def test_zero_is_a_measurement_and_not_missing(local):
    original = local.http.json

    async def zeros():
        return {**await original(), "prompt_eval_count": 0, "eval_count": 0}

    local.http.json = zeros
    before = len(rows(local))
    assert local.send().json()["usage"] == dict.fromkeys(USAGE, 0)
    assert receipt(local) == [("completed", "fixture", "ollama", 0, 0, 0)]
    assert len(rows(local)) == before + 1


@pytest.mark.parametrize("stream", [False, True])
def test_paid_model_still_checks_the_dollar_quota(local, world, monkeypatch, stream):
    from lamb.completions import main
    from tests.test_access_keys import BYPASS

    db, aid = local.db, local.aid
    db.update_organization_config(world["org_a"], {
        "features": {"api_access": True},
        "setups": {"default": {"providers": {"openai": {"enabled": True, "models": ["gpt-4o"],
                                                        "base_url": "http://127.0.0.1:9/v1",
                                                        "api_key": "test-provider"}}}},
    })
    config = dict(json.loads(BYPASS), connector="openai", llm="gpt-4o")
    sql(db, f"UPDATE {db.table_prefix}assistants SET api_callback=? WHERE id=?", json.dumps(config), aid)
    checked = []
    monkeypatch.setattr(main.db_manager, "check_assistant_quota", lambda i, **_: checked.append(int(i)) or False)
    before = rows(local)
    assert local.send(stream=stream).status_code == 429
    assert checked == [aid] and rows(local) == before
    assert receipt(local) == [("refused", "gpt-4o", "openai", None, None, None)]


@pytest.mark.parametrize("options", [
    {"stream_options": {"include_usage": True}},
    {"stream": True, "stream_options": {"include_usage": "false"}},
    {"stream": True, "stream_options": {"extra": True}},
    {"stream": True, "stream_options": []},
])
def test_invalid_stream_option_is_refused_before_call(local, options):
    response = local.send(**options)
    assert response.status_code == 400
    assert "stream_options" in response.text and local.http.payloads == []
