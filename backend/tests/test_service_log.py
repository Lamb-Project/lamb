"""The service log is diagnostic. There is no copy of an end user's conversation."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
import httpx
import pytest

from creator_interface.kb_server_manager import KBServerManager
from lamb import service_log as log
from lamb.completions import main as runner
from tests.access_key_fixture import open_key
from tests.test_admin_keys import place
from tests.test_prompt_filter_integration import scenario


ORG = "/creator/admin/org-admin/service-log"
SITE = "/creator/admin/service-log"


def view(place, who, route=ORG):
    return place["client"].get(route, headers=place["people"][who][1])


def test_authenticated_routes_scope_results_and_count_without_content(place):
    db = place["db"]
    home, other = place["orgs"].values()
    for _ in range(2):
        log.record(home, "model", db=db, error=httpx.ConnectTimeout("prompt with a private-token"))
    log.record(other, "retrieval", status=401, db=db)
    log.record(home, "credential-data", db=db)
    log.record(home, "model", db=db, reason="student@invalid")
    log.record(None, "connector", db=db)
    assert place["client"].get(ORG).status_code in (401, 403)
    assert view(place, "member").status_code == 403
    assert view(place, "orgadmin", SITE).status_code == 403
    scoped = ORG + "?org=" + place["slug"]
    assert view(place, "stranger", scoped).status_code == 403
    for org in view(place, "orgadmin"), view(place, "system", scoped):
        assert org.status_code == 200, org.text
        row, = org.json()["items"]
        assert row["occurrences"] == org.json()["occurrences"] == 2
        assert row["service"] == "model" and row["reason"] == "timeout"
        assert set(row) == {"organization", "slug", "service", "reason", "first_seen", "last_seen", "occurrences"}
        assert "private-token" not in org.text and "student@" not in org.text
    rows = view(place, "system", SITE + "?limit=1").json()
    assert len(rows["items"]) == 1 and rows["total"] >= 2
    assert rows["items"] != view(place, "system", SITE + "?limit=1&offset=1").json()["items"]
    assert view(place, "system", SITE + "?limit=101").status_code == 422
    assert view(place, "orgadmin", ORG + "?offset=-1").status_code == 422
    with closing(db.get_connection()) as conn:
        raw = conn.execute(f"SELECT * FROM {db.table_prefix}service_incidents").fetchall()
        assert "private-token" not in str(raw) and "student@" not in str(raw)


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_service_counts_are_atomic_hourly_bounded_and_survive_prefix_changes(tmp_path, journal):
    for p in ("", "T_"):
        db = SimpleNamespace(table_prefix=p, get_connection=lambda: sqlite3.connect(tmp_path / "events.sqlite"))
        with closing(db.get_connection()) as c, c:
            assert c.execute(f"PRAGMA journal_mode={journal}").fetchone()[0] == journal
            c.execute(f"CREATE TABLE {p}organizations(id INTEGER PRIMARY KEY, name TEXT, slug TEXT)")
            c.execute(f"INSERT INTO {p}organizations VALUES(1, 'Home', 'home')")
            log.create_schema(c.cursor(), p)
            log.create_schema(c.cursor(), p)
        with patch.object(log, "time", SimpleNamespace(time=lambda: 7200)):
            # The counter must add every committed write. Allow SQLite's normal five-second
            # wait here so a slow runner cannot turn this into a test of the drop policy.
            with patch.object(log, "_BUSY_TIMEOUT_MS", 5000), ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(lambda _: log.record(1, "model", db=db, status=429), range(12)))
            data = log.page(db, 1, limit=1, offset=0)
            assert data["total"] == 1 and data["occurrences"] == 12
        with patch.object(log, "time", SimpleNamespace(time=lambda: 10800)):
            log.record(1, "model", db=db, status=429)
            assert log.page(db, 1, limit=2, offset=0)["total"] == 2
        with patch.object(log, "time", SimpleNamespace(time=lambda: 7200 + 30 * 86400)):
            assert log.page(db, 1, limit=2, offset=0)["total"] == 1
            log.record(1, "model", db=db, status=429)
            with closing(db.get_connection()) as c:
                assert c.execute(f"SELECT SUM(occurrences) FROM {p}service_incidents").fetchone()[0] == 2


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_busy_counter_preserves_the_request_error_and_recovers(tmp_path, caplog, journal):
    path = tmp_path / "events.sqlite"
    timeouts = []

    class ObservedConnection(sqlite3.Connection):
        def close(self):
            # Inspect the actual connection setting without relying on wall-clock timing.
            timeouts.append(self.execute("PRAGMA busy_timeout").fetchone()[0])
            super().close()

    db = SimpleNamespace(table_prefix="T_", get_connection=lambda: sqlite3.connect(path, factory=ObservedConnection))
    failure = TimeoutError("private provider details")
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute(f"PRAGMA journal_mode={journal}").fetchone()[0] == journal
        writer.execute("CREATE TABLE T_organizations(id INTEGER PRIMARY KEY, name TEXT, slug TEXT)")
        writer.execute("INSERT INTO T_organizations VALUES(1, 'Home', 'home')")
        log.create_schema(writer.cursor(), "T_")
        writer.commit()
        writer.execute("BEGIN IMMEDIATE")
        with pytest.raises(TimeoutError) as caught:
            with log.monitor(db, 1, "model"):
                raise failure
        assert caught.value is failure
        assert timeouts == [100]
        assert [r.getMessage() for r in caplog.records if r.name == log.__name__] == [
            "Service incident counter could not be updated"
        ]
        assert "private provider details" not in caplog.text
        assert writer.execute("SELECT COUNT(*) FROM T_service_incidents").fetchone()[0] == 0
        writer.rollback()

    log.record(1, "model", db=db, error=failure)
    assert timeouts == [100, 100]
    row, = log.page(db, 1, limit=1, offset=0)["items"]
    assert row["occurrences"] == 1 and row["reason"] == "timeout"


def test_health_may_succeed_before_the_real_request_fails(place):
    org = place["orgs"]["home"]
    manager = KBServerManager()
    async def run():
        user = {"organization_id": org, "email": "member@example.invalid"}
        def handle(request):
            if request.url.path == "/health":
                return httpx.Response(200)
            return httpx.Response(403, text="sensitive response")
        cfg = {"url": "http://local.invalid", "token": "private-token"}
        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        with patch.object(manager, "_get_kb_config_for_user", return_value=cfg), \
             patch("creator_interface.kb_server_manager.httpx.AsyncClient", return_value=client):
            assert await manager.is_kb_server_available(user)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            response = await log.kb_request(user, client.get, "http://local.invalid/collections/page")
            assert response.status_code == 403
        async def missing():
            return httpx.Response(404)
        await log.kb_request(user, missing)
        def down(request):
            raise httpx.ConnectError("sensitive address")
        client = httpx.AsyncClient(transport=httpx.MockTransport(down))
        with patch.object(manager, "_get_kb_config_for_user", return_value=cfg), \
             patch("creator_interface.kb_server_manager.httpx.AsyncClient", return_value=client):
            assert not await manager.is_kb_server_available(user)
    asyncio.run(run())
    entries = view(place, "orgadmin").json()["items"]
    assert {row["reason"] for row in entries if row["service"] == "knowledge"} == {"connection", "credentials"}
    assert "sensitive" not in json.dumps(entries)


def test_model_failures_include_streams_and_configuration_but_not_cancellation(scenario):
    from lamb.access_keys import migrate
    assistant, _, connector, manager, path = scenario
    manager.check_assistant_quota = lambda _: True
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE T_organizations(id INTEGER PRIMARY KEY,name TEXT,slug TEXT)")
        db.execute("INSERT INTO T_organizations VALUES(9,'Owner','owner')")
        migrate(db.cursor(), "T_")
        log.create_schema(db.cursor(), "T_")
    async def broken():
        yield "data: partial\n\n"
        raise TimeoutError("sensitive")
    async def run():
        body = {"messages": [{"role": "user", "content": "sensitive"}]}
        connector.side_effect = httpx.ConnectError("sensitive")
        response = await runner.run_lamb_assistant(body, assistant.id, key=open_key())
        assert response.status_code in (500, 502)
        connector.side_effect = None
        connector.return_value = broken()
        response = await runner.run_lamb_assistant({**body, "stream": True}, assistant.id, key=open_key())
        try:
            async for _ in response.body_iterator:
                pass
        except TimeoutError:
            pass  # The HTTP adapter may alternatively encode the failure as an SSE error.
        with patch.object(runner, "load_and_validate_plugins", side_effect=HTTPException(400, "missing")):
            with pytest.raises(HTTPException):
                await runner.run_lamb_assistant(body, assistant.id, key=open_key())
        with pytest.raises(asyncio.CancelledError):
            with log.monitor(manager, 9, "model"):
                raise asyncio.CancelledError()
        with pytest.raises(HTTPException):
            with log.monitor(manager, 9, "model"):
                raise HTTPException(422, "validation")
    with patch.object(runner, "db_manager", manager):
        asyncio.run(run())
    events = log.page(manager, None, limit=10, offset=0)
    assert events["occurrences"] == 3
    assert {(e["service"], e["reason"]) for e in events["items"]} == {
        ("model", "connection"), ("model", "timeout"), ("connector", "configuration")}


def test_instrumentation_failure_keeps_the_original_exception():
    broken = SimpleNamespace(table_prefix="X_", get_connection=lambda: None)
    with pytest.raises(RuntimeError, match="user request"):
        with log.monitor(broken, 2, "model"):
            raise RuntimeError("user request")


def test_creator_page_and_assistant_retrieval_are_charged_to_their_own_organizations(place):
    from tests.test_kb_pages import call
    from lamb.completions.rag import simple_rag
    from tests.test_prompt_filters import assistant
    import requests

    response, _ = call(place, 503)
    assert response.status_code == 502
    with patch.object(simple_rag, "OrganizationConfigResolver") as config, \
         patch.object(simple_rag.requests, "post", side_effect=requests.Timeout("sensitive question")):
        config.return_value.get_knowledge_base_config.return_value = {"server_url": "http://local.invalid", "api_token": "fixture"}
        simple_rag.rag_processor(messages=[{"role": "user", "content": "sensitive question"}],
                                 assistant=assistant(name="Test", owner="owner@example.invalid",
                                                     organization_id=place["orgs"]["other"], RAG_collections="8"))
    seen = lambda who: {(row["service"], row["reason"]) for row in view(place, who).json()["items"]}
    assert ("knowledge", "unavailable") in seen("orgadmin")
    assert ("retrieval", "timeout") not in seen("orgadmin")
    assert ("retrieval", "timeout") in seen("stranger")
