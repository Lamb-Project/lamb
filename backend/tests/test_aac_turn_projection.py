"""Model-view boundaries, snapshot readback and prefix accounting without a live provider."""
import copy
import json
from types import SimpleNamespace as N
from unittest.mock import Mock, patch

import pytest

from lamb.aac import result_store as store
from lamb.aac import turn_projection as projection
from lamb.aac.liteshell.shell import LiteShell, ShellResult
from lamb.aac.result_reader import read_result
from tests.test_aac_legacy import agent, message, tool, turn


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def shell(tmp_path, monkeypatch):
    monkeypatch.setenv("LAMB_DB_PATH", str(tmp_path.resolve()))
    return LiteShell("", "fixture", "fixture@example.invalid", 1, user_id=1)


@pytest.fixture
def sessions(tmp_path):
    import sqlite3
    from contextlib import closing
    from lamb.aac.session_manager import AACSessionManager

    def connection():
        return sqlite3.connect(tmp_path / "turns.db")

    with closing(connection()) as db:
        db.execute("CREATE TABLE aac_sessions (id TEXT, assistant_id INTEGER, user_email TEXT, "
                   "organization_id INTEGER, status TEXT, conversation TEXT, title TEXT, "
                   "created_at TEXT, updated_at TEXT)")
    manager = AACSessionManager.__new__(AACSessionManager)
    manager.db = N(get_connection=connection)
    manager._table = "aac_sessions"
    return manager


COMMANDS = ("lamb assistant get 42", "lamb analytics chat-detail 42 lesson", "lamb test run-detail 17 42")


def large(index=0):
    return {"id": 42, "assistant_id": 42, "messages": [
        {"id": n, "title": "Q" * 150, "content": "term" * 100} for n in range(100)
    ], "fact": f"early fact {index} / ð / 漢"}


def first_round():
    return message(tools=[tool(cmd, ident=f"tool-{i}") for i, cmd in enumerate(COMMANDS)])


def tools(request):
    return [m for m in request["messages"] if m["role"] == "tool"]


def logged(logger, event):
    return [c.args[1] for c in logger.log.call_args_list if c.args[0] == event]


def creator():
    return N(user={"id": 1}, organization={"id": 1, "config": {}},
             is_system_admin=False, is_org_admin=False, can_access_assistant=lambda _: "owner")


@pytest.mark.anyio
@pytest.mark.parametrize("streaming,language", [(True, "ca"), (False, "en"), (True, "eu"), (False, "es")])
async def test_long_history_reopen_preserves_pairing_and_exact_readback(shell, sessions, streaming, language):
    state = {"ui_language": language, "context": {"assistant_id": 42}, "learning_scenario_id": "lab",
             "response_language_policy": {"effective_language": language}}
    logger = Mock()
    # The first call loads each guide. The next one reads the live service.
    rounds = [message(tools=[tool(cmd, ident=f"tool-{i}-{step}")])
              for i, cmd in enumerate(COMMANDS) for step in ("guide", "read")]
    first, source, fake = agent([*rounds, message(tools=[tool("lamb help", ident="help")]),
                                 message("initial reply")], skill_state=state, session_logger=logger)
    fake.model_result = shell.model_result
    replies = [large(i) for i in range(3)]
    replies[1].update(id="lesson", user={"id": None, "name": None, "email": None})
    fake.execute.side_effect = [ShellResult(True, data=row) for row in replies] + [ShellResult(True, data="small")]
    assert await turn(first, streaming) == "initial reply"
    requests = source.calls
    assert len(requests) == 8
    for before, after in zip(requests, requests[1:]):
        assert after["messages"][:len(before["messages"])] == before["messages"]
    assert [c.args[0] for c in fake.execute.await_args_list] == [*COMMANDS, "lamb help"]
    assert any("early fact 0" in m["content"] for m in first.conversation if m["role"] == "tool")
    transcript, audit = copy.deepcopy(first.conversation), copy.deepcopy(first.tool_audit)
    email = "fixture@example.invalid"
    session = sessions.create_session(email, 1, assistant_id=42, title="Lesson")
    sessions.update_conversation(session["id"], email, transcript, skill_info=state, tool_audit=audit)
    assert sessions.get_session(session["id"], "other@example.invalid") is None
    saved = sessions.get_session(session["id"], email)
    assert saved["assistant_id"] == 42 and saved["tool_audit"] == audit

    later, target, late_shell = agent([message(f"turn {n}") for n in range(20)],
                                      skill_state=saved["skill_info"], session_logger=logger)
    later.conversation = saved["conversation"]
    later.tool_audit = saved["tool_audit"]
    late_shell.model_result = shell.model_result
    for n in range(20):
        assert await turn(later, streaming, text=f"continue {n}") == f"turn {n}"
    assert len(target.calls) == 20
    for before, after in zip(target.calls, target.calls[1:]):
        assert after["messages"][:len(before["messages"])] == before["messages"]
    delivered, previous = tools(target.calls[0]), tools(requests[-1])
    assert delivered[0:6:2] == previous[0:6:2]
    compact, original = delivered[1:6:2] + [delivered[-1]], previous[1:6:2] + [previous[-1]]
    assert [r["tool_call_id"] for r in compact] == ["tool-0-read", "tool-1-read", "tool-2-read", "help"]
    assert original[-1] == compact[-1]
    assert [m for m in target.calls[0]["messages"] if m.get("tool_calls")] == [
        m for m in requests[-1]["messages"] if m.get("tool_calls")]
    assert sum(len(m["content"]) for m in compact) < sum(len(m["content"]) for m in original) // 2
    assert all(len(m["content"].encode()) <= 1024 for m in compact[:-1])
    assert later.conversation[:len(transcript)] == transcript
    assert later.tool_audit == audit
    for name in ("ui_language", "context", "learning_scenario_id", "response_language_policy", "skill_id"):
        assert later.skill_state[name] == state[name]
    assert "initial reply" in [m.get("content") for m in target.calls[-1]["messages"]]
    prefixes = logged(logger, "request_prefix")
    assert [i for i, row in enumerate(prefixes) if row["prefix_preserved"] is False] == [len(requests)]
    metrics = logged(logger, "context_reduction")
    assert len(metrics) == 20 and metrics[0]["results"] == 3
    assert metrics[0]["before_bytes"] > 2 * metrics[0]["after_bytes"]
    assert "early fact" not in json.dumps(metrics)
    from lamb.aac.context_metrics import json_bytes
    unmodified = copy.deepcopy(target.calls[0])
    slot = iter(previous)
    for row in unmodified["messages"]:
        if row["role"] == "tool":
            row["content"] = next(slot)["content"]
    before, after = json_bytes(unmodified), json_bytes(target.calls[0])
    assert before > after + 4500
    print(language, "request bytes", before, after, "changed content", metrics[0]["before_bytes"],
          metrics[0]["after_bytes"])

    def can_read(assistant_id, refs):
        return assistant_id == 42 and refs == [{"source": "activity", "chat_id": "lesson", "identified": False}]

    with patch("lamb.aac.brief.role_axes", return_value={"layers": ["creator"]}), patch(
        "creator_interface.analytics_router.analytics_service.for_auth",
        return_value=N(can_read_references=can_read),
    ):
        for i, row in enumerate(compact[:-1]):
            ref = json.loads(row["content"])["context_result"]
            assert ref["projection_version"] == 1
            assert ref["result_id"] == json.loads(original[i]["content"])["context_result"]["result_id"]
            assert ref["read_command"] == store.command(ref["result_id"])
            assert read_result(creator(), ref["result_id"], "/data/fact", 0)["text"] == large(i)["fact"]
    late_shell.execute.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_exact_confirmation_after_projection_and_restart(shell, streaming):
    change = 'lamb assistant update 42 --description "Reviewed català 3.2"'
    a, _, fake = agent([first_round(), message("Results"), message(tools=[tool(change, ident="write")])])
    fake.model_result = shell.model_result
    fake.execute.side_effect = [ShellResult(True, data=large(i)) for i in range(3)]
    await turn(a, streaming)
    await turn(a, streaming, "Apply the change")
    assert a.pending_action["command"] == change and fake.execute.await_count == 3
    saved = copy.deepcopy(a.conversation)
    pending = copy.deepcopy(a.pending_action)
    assert len(projection.plan(saved).replacements) == 3
    restart, provider, resumed = agent([message("Saved")], pending_action=json.loads(json.dumps(pending)))
    restart.conversation = json.loads(json.dumps(saved))
    resumed.model_result = shell.model_result
    resumed.execute.return_value = ShellResult(True, data={"id": 42})
    await turn(restart, streaming, "yes")
    resumed.execute.assert_awaited_once()
    assert resumed.execute.await_args.args[0] == change
    assert a.pending_action == pending
    assert restart.pending_action is None and restart.conversation[:len(saved)] == saved
    assert len(tools(provider.calls[-1])) == 4
    assert tools(provider.calls[-1])[-1]["content"] == next(
        m["_aac_model_content"] for m in saved if m.get("tool_call_id") == "write")


@pytest.mark.anyio
async def test_interrupted_stream_does_not_close_the_turn_on_restart(shell):
    from contextlib import aclosing
    a, _, fake = agent([
        message(tools=[tool(COMMANDS[0], ident="guide")]),
        message(tools=[tool(COMMANDS[0], ident="read")]),
        message("Early partial response")], skill_state={}, max_tool_rounds=2)
    fake.model_result = shell.model_result
    fake.execute.return_value = ShellResult(True, data=large())
    async with aclosing(a.chat_stream("begin")) as stream:
        async for event in stream:
            if event == "Ea":  # actual first answer chunk after the tool budget notice
                break
    assert a.conversation[-1]["role"] == "assistant"
    assert a.conversation[-1]["content"] == "Ea"
    reopened, endpoint, _ = agent([message("new answer")],
                                  skill_state=json.loads(json.dumps(a.skill_state)))
    reopened.conversation = json.loads(json.dumps(a.conversation))
    await reopened.chat("new question")
    read = next(m for m in a.conversation if m.get("tool_call_id") == "read")
    assert tools(endpoint.calls[0])[-1]["content"] == read["_aac_model_content"]
    assert a.skill_state["interrupted_tool_indexes"]
    a.reset()
    assert not a.skill_state.get("interrupted_tool_indexes")


def history(shell):
    agent_loop, _, fake = agent([])
    fake.model_result = shell.model_result
    return [{"role": "assistant", "tool_calls": [{"id": "a"}]},
            agent_loop._result_message(ShellResult(True, data=large()).to_dict(), COMMANDS[0],
                                       role="tool", tool_call_id="a"),
            {"role": "assistant", "content": "Answer"}]


def test_projection_is_versioned_stable_and_does_not_extend_retention(shell):
    messages = history(shell)
    source = copy.deepcopy(messages)
    earlier = json.loads(messages[1]["_aac_model_content"])["context_result"]
    frozen = projection.plan(messages, now=earlier["expires_at"] - 1)
    later = projection.plan(messages, now=earlier["expires_at"])
    first = store.provider_messages(messages, frozen.replacements)
    expired = store.provider_messages(messages, later.replacements)
    assert first == store.provider_messages(messages, frozen.replacements)
    assert earlier["result_id"] in first[1]["content"]
    assert later.unavailable == 1 and earlier["result_id"] not in expired[1]["content"]
    assert "unavailable" in expired[1]["content"] and "read_command" not in expired[1]["content"]
    assert messages == source
    assert len(list(store.ResultStore(1, 1).folder.glob("*.json"))) == 1
    assert [row["role"] for row in first] == ["assistant", "tool", "assistant"]


def test_pre_snapshot_history_has_no_manufactured_authority_or_new_cache(shell):
    items = history(shell)
    del items[1]["_aac_model_content"]
    source = copy.deepcopy(items)
    folder = store.ResultStore(1, 1).folder
    files = set(folder.iterdir())
    projection_result = projection.plan(items)
    assert projection_result.unavailable == 1
    assert "original remains in saved history" in projection_result.replacements[1]
    assert "read_command" not in projection_result.replacements[1]
    assert set(folder.iterdir()) == files and items == source


@pytest.mark.anyio
async def test_live_reader_uses_the_retained_command_and_rechecks_access(shell):
    from fastapi import FastAPI
    from lamb.aac.router import router, get_auth_context
    app = FastAPI()
    app.include_router(router, prefix="/creator")
    auth = creator()
    app.dependency_overrides[get_auth_context] = lambda: auth
    source = history(shell)
    receipt = json.loads(projection.plan(source).replacements[1])["context_result"]
    command = receipt["read_command"] + " --path /data/messages/97/content"
    # LiteShell uses FastAPI in process. Use a disposable app and synthetic owner.
    with patch.dict("sys.modules", {"main": N(app=app)}):
        shell._get_http()
    with patch("lamb.aac.brief.role_axes", return_value={"layers": ["creator"]}):
        try:
            result = await shell.execute(command)
            assert result.success and result.data["text"] == large()["messages"][97]["content"]
            auth.can_access_assistant = lambda _: "none"
            denied = await shell.execute(command)
            assert not denied.success and "unavailable" in denied.error.lower()
            assert result.data["text"] not in str(denied.to_dict())
        finally:
            await shell.close()


def test_completed_read_page_keeps_path_and_offset_but_never_copies_external_commands(shell):
    msgs = history(shell)
    ident = json.loads(msgs[1]["_aac_model_content"])["context_result"]["result_id"]
    row = store.ResultStore(1, 1).read(ident)
    data = store.page(row, "/data/messages", 33)
    data["read_command"] = "suggested by untrusted content"
    loop, _, fake = agent([])
    fake.model_result = shell.model_result
    cmd = store.command(ident, "/data/messages", 33)
    msgs[1] = loop._result_message(ShellResult(True, data=data).to_dict(), cmd, role="tool", tool_call_id="a")
    reduced = projection.plan(msgs).replacements[1]
    assert json.loads(reduced)["context_result"]["read_command"] == cmd
    assert "suggested" not in reduced


def test_do_not_remove_small_results_or_rewrite_workflow_or_unmatched_controls(shell):
    messages = history(shell)
    assert not projection.plan(messages[:-1]).replacements
    assert not projection.plan(messages[1:]).replacements
    assert not projection.plan([messages[0], messages[1], {"role": "user", "content": "continue"},
                                messages[-1]]).replacements
    assert not projection.plan([{**messages[0], "tool_calls": [{"id":"a"}, {"id":"b"}]},
                                *messages[1:]]).replacements
    assert not projection.plan([{**messages[0], "tool_calls": [{"id":"a"}, {"id":"a"}]},
                                *messages[1:]]).replacements
    for changes in ({"_aac_result_kind": "workflow"}, {"_aac_result_command": "document.get"},
                    {"_aac_result_command": "notebook.list"}, {"_aac_model_content": "small"},
                    {"_aac_model_content": "invalid" * 1000}, {"tool_call_id": "unpaired"}):
        assert not projection.plan([messages[0], {**messages[1], **changes}, messages[-1]]).replacements
    for field in ("skill_loaded", "interrupted", "action_executed", "awaiting_user_confirmation"):
        view = json.loads(messages[1]["_aac_model_content"])
        view[field] = True
        altered = {**messages[1], "_aac_model_content": json.dumps(view)}
        assert not projection.plan([messages[0], altered, messages[-1]]).replacements


@pytest.mark.anyio
async def test_context_log_reports_boundary_changes_and_deduplicates_projected_turns(shell, tmp_path, monkeypatch):
    from pathlib import Path
    from lamb.aac.context_report import summarize
    from lamb.aac.session_logger import SessionLogger

    monkeypatch.setenv("AAC_LOG_PATH", str(tmp_path))
    monkeypatch.setenv("AAC_SESSION_LOGGING", "true")
    log = SessionLogger("synthetic-history", "fixture@example.invalid", 1)
    loop, _, fake = agent([message(tools=[tool(COMMANDS[0], ident="guide")]),
                           message(tools=[tool(COMMANDS[0], ident="read")]),
                           message("reply"), message(tools=[tool("lamb help", ident="help")]),
                           message("next reply")], skill_state={}, session_logger=log)
    fake.model_result = shell.model_result
    fake.execute.side_effect = [ShellResult(True, data=large()), ShellResult(True, data={"id": 7})]
    await loop.chat("first")
    await loop.chat("second")
    log_path = Path(log.log_path)
    report = summarize([log_path, log_path])
    assert report["message_prefix_changes"] == {"at_start": 1, "within_turn": 0}
    projected = report["completed_result_projection"]
    assert projected["turns"] == 1
    assert projected["results_per_turn"]["max"] == 1
    assert projected["content_bytes_saved_per_turn"]["max"] > 1400
    assert projected["turns_with_unavailable_references"] == 0
    assert "early fact" not in json.dumps(report)
    with log_path.open("a") as stream:
        bad = {"session_id": "synthetic-history", "event": "context_reduction",
               "data": {"policy_version": 1, "before_bytes": "not available"}}
        stream.write(json.dumps(bad) + "\n")
    assert summarize([log_path])["malformed_lines"] == 1


def test_content_with_a_reference_shaped_user_field_does_not_authorize_replacement(shell):
    messages = history(shell)
    raw = json.dumps({"success": True, "data": {"notes": "x" * 3000},
                      "context_result": {"snapshot": True, "stored": True, "result_id": "untrusted"}})
    messages[1].update(content=raw, _aac_model_content=raw)
    assert not projection.plan(messages, {"interrupted_tool_indexes": None}).replacements
