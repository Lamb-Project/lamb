"""What reaches the teacher for approval, and what the active workflow sees after a read."""
import copy
import json
import shlex

import pytest

from lamb.aac.pack_loader import load_pack
from tests.test_aac_auto_work import agent, prepare, proposal, tool


def new_criterion():
    return {"name": "Explanation", "description": "Makes the count intelligible.", "weight": 100,
            "levels": [{"label": "Shown", "score": 10, "description": "Connects the input to the count."},
                       {"label": "Absent", "score": 0, "description": "No link to the input."}]}


def create_step(criterion, extra=""):
    encoded = shlex.quote(json.dumps([criterion], ensure_ascii=False))
    command = f"lamb rubric create Lab --criteria {encoded} {extra}".strip()
    return {"title": "Design a marking rubric", "steps": [
        {"id": "save", "title": "Save rubric", "command": command}]}


@pytest.mark.asyncio
@pytest.mark.parametrize("change, message", [
    (lambda c: c.pop("description"), "description"),
    (lambda c: c.update(description=""), "description"),
    (lambda c: c["levels"][1].pop("description"), "description"),
    (lambda c: c.update(levels=[None, {}]), "level"),
    (lambda c: c["levels"].pop(), "level"),
    (lambda c: c["levels"][0].update(label=" "), "label"),
    (lambda c: c.update(weight=-1), "weight"),
])
async def test_bad_rubric_is_returned_for_repair_before_asking_the_teacher(change, message):
    a, _, _ = agent()
    item = new_criterion()
    change(item)
    result = await prepare(a, create_step(item))
    assert not result.get("success") and not a.pending_action, result
    assert "Step save" in result["error"] and message in result["error"].lower()
    assert not a.auto_work.writes()
    fixed = await prepare(a, create_step(new_criterion()))
    assert fixed.get("awaiting_user_confirmation") and not a.auto_work.writes()


@pytest.mark.asyncio
@pytest.mark.parametrize("option", ["--max-score 0", "--scoring-type unknown"])
async def test_malformed_scale_never_reaches_a_card(option):
    a, _, _ = agent()
    result = await prepare(a, create_step(new_criterion(), option))
    assert not result.get("success") and not a.pending_action, result
    assert not a.auto_work.writes()


@pytest.mark.asyncio
@pytest.mark.parametrize("scale", [10, 100])
async def test_valid_local_scales_and_missing_ids_remain_unchanged_in_the_card(scale):
    a, _, _ = agent()
    criterion = new_criterion()
    step = create_step(criterion, f"--max-score {scale}")
    result = await prepare(a, step)
    assert result.get("awaiting_user_confirmation")
    words = shlex.split(a.pending_action["plan"]["steps"][0]["command"])
    assert json.loads(words[words.index("--criteria") + 1]) == [criterion]
    assert words[words.index("--max-score") + 1] == str(scale)
    assert not a.auto_work.writes()


@pytest.mark.parametrize("beta,workflow,ok,command,expected", [
    (True, "inspect-activity", True, "learning-scenario selected current", True),
    (True, "inspect-activity", False, "learning-scenario selected current", False),
    (True, "inspect-activity", True, "learning-scenario list", False),
    (True, "manage-learning-scenarios", True, "learning-scenario selected current", False),
    (False, "inspect-activity", True, "learning-scenario selected current", False),
])
def test_scenario_read_prompts_only_the_active_beta_analyst(beta, workflow, ok, command, expected):
    a, _, _ = agent()
    a.pack = load_pack({"pack_line": "beta", "pack_dev_mode": True}) if beta else load_pack()
    a.skill_state["skill_id"] = workflow
    payload = {"success": ok, "data": {"scenario": None, "workflow_reminder": "ordinary content"}}
    original = copy.deepcopy(payload)
    a.shell.model_result = lambda cmd, result: result
    item = a._result_message(payload, "lamb " + command, role="tool", tool_call_id="read")
    assert payload == original == json.loads(item["content"])
    model = json.loads(item["_aac_model_content"])
    assert model["data"] == original["data"]
    if expected:
        note = model.pop("workflow_reminder")
        assert a.pack.data("routing.yaml")["ACTIVITY_SCOPE_NOTE"] in note
        assert "Full audit" in note and "ordinary content" not in note
    assert model == original


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [
    "good --notes Done", "7 unknown", "7 good --assistant 8", "mixed -a 7 --assistant 9", "bad --assistant ''",
    "7 good -n First --notes Second",
])
async def test_invalid_evaluation_never_reaches_a_teacher(arguments):
    a, h, _ = agent()
    await prepare(a, proposal(report=None))
    await a._resolve_pending_action("yes")
    assert (await a._execute_tool(tool("lamb plan execute")))["success"]
    result = await a._execute_tool(tool("lamb test evaluate run_1 " + arguments))
    assert not result.get("success") and not a.pending_action, result
    assert "assistant" in result["error"].lower() or "notes" in result["error"].lower()
    assert not h.evaluations and len(h.runs) == 1
    # Failed validation consumes no previous grant. Retry the correction once.
    saved = await a._execute_tool(tool("lamb test evaluate run_1 7 good --notes Done"))
    assert saved["success"] and not a.pending_action and len(h.evaluations) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", ["7 good", "good 7", "good --assistant 7", "good -a 7"])
async def test_approved_evaluation_keeps_the_teachers_evidence(arguments):
    a, h, _ = agent()
    await prepare(a, proposal(report=None))
    await a._resolve_pending_action("yes")
    assert (await a._execute_tool(tool("lamb plan execute")))["success"]
    result = await a._execute_tool(tool("lamb test evaluate run_1 " + arguments + ' -n "Correct mark"'))
    assert result.get("success") and not a.pending_action
    assert h.evaluations == [{"evaluator": "legatus", "verdict": "good", "notes": "Correct mark"}]


@pytest.mark.parametrize("data,selected", [
    ({"scenario":None, "scenario_id":None}, False),
    ({"scenario":{"id":"a"}, "scenario_id":"a", "unavailable":True}, False),
    ({"scenario":{"id":"a", "title":"Teacher choice"}, "scenario_id":"a"}, True),
])
@pytest.mark.parametrize("scope", ["propose", "full"])
def test_activity_prompt_reflects_the_session_and_actual_selection(data, selected, scope):
    a, _, _ = agent()
    a.pack = load_pack({"pack_line": "beta", "pack_dev_mode": True})
    a.skill_state.update(skill_id="inspect-activity", context={"analysis_scope":scope})
    reply = {"success":True,"data":data}
    note = a.activity_scope_note("learning-scenario.selected", reply)
    assert ("No usable scenario" in note) is (not selected)
    assert ("Compare the selected scenario" in note) is selected
    assert ("Full audit was selected" in note) is (scope == "full")
    assert ("Which focus" in note) is (scope != "full")
    assert "general analysis" in note and "Teacher choice" not in note


def test_a_scenario_reminder_cannot_overflow_the_tool_budget():
    from lamb.aac.result_store import RESULT_BYTES, encode

    a, _, _ = agent()
    a.pack = load_pack({"pack_line": "beta", "pack_dev_mode": True})
    a.skill_state.update(skill_id="inspect-activity", context={})
    reply = {"success":True,"data":{"scenario":{"description":""}}}
    reply["data"]["scenario"]["description"] = "x" * (RESULT_BYTES - len(encode(reply)) - 2)
    a.shell.model_result = lambda cmd, result: result
    view = a._result_message(reply, "lamb learning-scenario selected current", role="tool", tool_call_id="read")
    assert len(view["_aac_model_content"].encode()) <= RESULT_BYTES
    assert json.loads(view["_aac_model_content"]) == reply == json.loads(view["content"])


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("guide", ["inspect-activity", "improve-assistant", "test-and-evaluate"])
async def test_report_edit_instructions_reach_the_active_guide(guide, streaming):
    from lamb.aac.liteshell.shell import ShellResult
    from tests.test_aac_legacy import agent as classroom, message, tool as command, turn
    from tests.test_aac_saved_report_followup import REPORT_ID, REQUEST, state

    read = f"lamb analytics report 7 {REPORT_ID}"
    steps = [message(tools=[command(read, ident="read")])]
    if guide != "inspect-activity":
        steps.append(message(tools=[command(
            f"lamb skill load {guide} --assistant 7 --language en", ident="switch"
        )]))
    a, provider, shell = classroom([*steps, message("Ready for review")])
    shell.execute.return_value = ShellResult(True, data={
        "id": REPORT_ID, "assistant_id": 7,
        "content": "End every explanation with the question ‘Where did the water go?’",
    })
    a.pack = load_pack({"pack_line": "beta", "pack_dev_mode": True})
    a.skill_state = state()
    a.skill_state["brief"]["glossary"] = a.pack.data("glossary/en.yaml")
    guide_text = a.activate_skill("inspect-activity", a.skill_state["context"], reason="user_turn")
    a.conversation.append({"role":"user", "content":"[System: Workflow instructions]\n" + guide_text})
    await turn(a, streaming, REQUEST)
    assert a.skill_state["skill_id"] == guide
    assert a.pending_action is None
    shell.execute.assert_awaited_once_with(read)
    request = provider.calls[-1]["messages"]
    assert any("Where did the water go?" in m.get("content", "") for m in request if m.get("content"))
    active = next(m["content"] for m in reversed(request)
                  if f"Active workflow: {guide} " in (m.get("content") or ""))
    assert "when, where and how often" in active
    if guide == "test-and-evaluate":
        assert "Check every applicable reply" in active
