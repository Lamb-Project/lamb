"""An approval is one attempt. Preserve the route across stateless requests."""
import asyncio
import json
from unittest.mock import Mock

import pytest

from lamb.aac.approval_controls import action_id, validate_decision
from lamb.aac.session_logger import SessionLogger
from lamb.aac.unguided import summarize
from tests.test_aac_auto_work import agent, prepare, proposal
from tests.test_aac_legacy import tool
from tests.test_aac_unguided_commands import PackWithout, prepared, unguided


@pytest.mark.asyncio
@pytest.mark.parametrize("decision,outcome", [
    ("approve", "succeeded"), ("approve", "failed"), ("reject", "rejected"),
    ("edit", "cancelled"), ("approve", "interrupted")])
async def test_resolution_after_reopening_is_one_attempt(tmp_path, monkeypatch, decision, outcome):
    monkeypatch.setenv("AAC_LOG_PATH", str(tmp_path))
    monkeypatch.setenv("AAC_SESSION_LOGGING", "true")
    pack = PackWithout(lambda key: key.startswith("assistant."))
    original, _, _ = prepared(pack)
    original.session_logger = SessionLogger("fixture", "teacher@test", 7)
    command = "lamb assistant delete 34719"
    result = await original._execute_tool(tool(command))
    assert result["awaiting_user_confirmation"]
    saved = json.loads(json.dumps(original.pending_action))
    identity = action_id(saved)
    # A new agent may load a different pack while resolving this exact card.
    resumed, _, shell = prepared(PackWithout(lambda key: False))
    resumed.session_logger = SessionLogger("fixture", "teacher@test", 7)
    resumed.pending_action = saved
    resumed.approval_decision = validate_decision(
        {"pending_action": saved}, {"approval": {"action_id": identity, "decision": decision}})
    if outcome == "failed":
        shell.execute.side_effect = ValueError("private operation details")
    if outcome == "interrupted":
        shell.execute.side_effect = asyncio.CancelledError
        with pytest.raises(asyncio.CancelledError):
            await resumed._resolve_pending_action("teacher's private reply")
    else:
        await resumed._resolve_pending_action("teacher's private reply")
    assert resumed.pending_action is None
    if decision == "approve":
        shell.execute.assert_awaited_once_with(command)
    else:
        shell.execute.assert_not_awaited()
    row, = summarize()
    assert row["attempts"] == row[outcome] == 1
    assert row["awaiting_approval"] == 0 and row["command"] == "assistant.delete"
    events = [json.loads(line)["data"] for log in tmp_path.rglob("*.jsonl")
              for line in log.read_text().splitlines() if '"unguided_command"' in line]
    assert len(events) == 2
    assert {e["attempt_id"] for e in events} == {saved["unguided"]["attempt_id"]}
    assert {e["outcome"] for e in events} == {"awaiting_approval", outcome}
    for event in events:
        assert set(event) == {"attempt_id", "outcome", "command", "reason", "pack_version"}
        assert event["attempt_id"] not in (saved["nonce"], identity)
        assert event["command"] == "assistant.delete" and event["reason"] == "no_guide"
        assert event["pack_version"] == pack.version


@pytest.mark.asyncio
@pytest.mark.parametrize("failed", [False, True])
async def test_plan_steps_are_observed_without_loading_a_guide_or_granting_extra_approval(failed):
    a, http, _ = agent()
    http.fail = failed
    a.pack = PackWithout(lambda key: key.startswith("test."))
    a.session_logger = Mock()
    a.skill_state.update(context={}, brief={"layers": ["creator"]})
    response = await prepare(a, proposal())
    assert response["awaiting_user_confirmation"] and not http.cases and not unguided(a)
    await a._resolve_pending_action("yes")
    await a._execute_tool(tool("lamb plan execute"))
    assert not a.pending_action and len(http.cases) == 1 and http.calls == 1
    events = unguided(a)
    assert [(e["command"], e["outcome"]) for e in events] == [
        ("test.add", "succeeded"), ("test.run", "failed" if failed else "succeeded")]
    assert "hello" not in json.dumps(events) and "active_snapshot" not in a.skill_state
    assert (await a._execute_tool(tool("lamb assistant delete 7")))["awaiting_user_confirmation"]


def test_out_of_order_duplicate_and_uncorrelated_older_events(tmp_path):
    def event(outcome, **extra):
        return json.dumps({"ts": "2026-01-02T03:04:05Z", "event": "unguided_command", "session_id": "s",
                           "data": {"command": "kb.create", "reason": "no_guide",
                                    "outcome": outcome, "pack_version": "2.0", **extra}})

    (tmp_path / "first.jsonl").write_text(event("rejected", attempt_id="x")+"\n")
    (tmp_path / "later.jsonl").write_text("\n".join([
        event("awaiting_approval", attempt_id="x"), event("rejected", attempt_id="x"),
        event("succeeded"), event("succeeded"), event("awaiting_approval", attempt_id="b")]))
    row, = summarize(tmp_path)
    assert row["attempts"] == 4 and row["succeeded"] == 2
    assert row["rejected"] == row["awaiting_approval"] == 1


@pytest.mark.asyncio
async def test_an_available_guide_is_not_counted_as_missing_in_a_plan():
    a, _, _ = agent()
    a.pack = PackWithout(lambda key: False)
    a.session_logger = Mock()
    a.skill_state.update(context={}, brief={"layers": ["creator"]})
    # This branch already has a guide for test.add. No plan step should load
    # or switch guides as a side effect of collecting aggregate statistics.
    response = await prepare(a, proposal())
    assert response["awaiting_user_confirmation"]
    await a._resolve_pending_action("yes")
    assert (await a._execute_tool(tool("lamb plan execute")))["success"]
    assert "active_snapshot" not in a.skill_state
    assert "test.add" not in [e["command"] for e in unguided(a)]
