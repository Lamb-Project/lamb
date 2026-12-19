"""Provider diagnostics with the real connector and an offline HTTP transport."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace

import httpx
import pytest

from lamb import service_log as log


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("failure,category", [
    (401, "credentials"), (403, "credentials"), (429, "rate_limit"), (503, "unavailable"),
    (504, "timeout"), (httpx.ReadTimeout, "timeout"), (httpx.ConnectError, "connection"),
])
async def test_real_connector_keeps_only_the_incident_category(tmp_path, monkeypatch, stream, failure, category):
    """Use the SDK, the sanitized connector error and the actual service counters."""
    from openai import AsyncOpenAI

    from lamb.completions.connectors import openai as connector
    from tests.test_openai_endpoint_defaults import organization

    private = "synthetic-private-diagnostic"
    _, resolver = organization(monkeypatch, "https://provider.example.test/v1")

    def exchange(request):
        if isinstance(failure, int):
            return httpx.Response(failure, json={"error": {"message": private}})
        raise failure(private, request=request)

    db = SimpleNamespace(table_prefix="", get_connection=lambda: sqlite3.connect(tmp_path / "events.sqlite"))
    with closing(db.get_connection()) as conn, conn:
        conn.execute("CREATE TABLE organizations(id INTEGER PRIMARY KEY, name TEXT, slug TEXT)")
        conn.execute("INSERT INTO organizations VALUES(71, 'Home', 'home'), (72, 'Other', 'other')")
        log.create_schema(conn.cursor(), "")
    client = AsyncOpenAI(api_key="synthetic-org-key", max_retries=0,
                         http_client=httpx.AsyncClient(transport=httpx.MockTransport(exchange)))
    monkeypatch.setattr(connector, "_openai_clients", {})
    monkeypatch.setattr(connector, "AsyncOpenAI", lambda **kwargs: client)
    invoke = log.monitored_connector(db, 71, connector.llm_connect)
    async with client:
        with pytest.raises(ValueError) as error:
            result = await invoke(messages=[{"role": "user", "content": "synthetic-private-question"}],
                                  stream=stream, llm="test-model", assistant_owner=resolver.assistant_owner)
            if stream:
                chunks, _ = result
                async for _ in log.monitored_stream(db, 71, chunks):
                    pytest.fail("A failed provider must not emit answer text")
    assert str(error.value) == "The configured model could not answer"
    visible = log.page(db, 71, limit=1, offset=0)
    assert visible["total"] == 1
    item, = visible["items"]
    assert (item["service"], item["reason"], item["occurrences"]) == ("model", category, 1)
    assert log.page(db, 72, limit=1, offset=0)["total"] == 0
    assert not any(token in json.dumps(visible) for token in
                   (private, "synthetic-private-question", "synthetic-org-key", "provider.example.test"))
