"""An incomplete condition must never become an unconditional step at approval (#568)."""
import pytest

from tests.test_aac_auto_work import agent, proposal
from tests.test_aac_structured_plans import course_plan, moodle_agent, plan_tool, PROMPT, step, step_commands


@pytest.mark.asyncio
@pytest.mark.parametrize("changes,field", [
    ({"when": "failure", "after": None}, "after"),
    ({"when": "failure", "after": ""}, "after"),
    ({"after": ["import_docs"]}, "after"),
    ({"after": {"ref": "import_docs"}}, "after"),
    ({"when": ["failure"]}, "when"),
    ({"after": "create_assistant"}, "after"),
    ({"after": "verify"}, "after"),
])
async def test_malformed_condition_is_correctable_before_any_review(changes, field):
    a, seen = moodle_agent()
    bad = course_plan()
    step(bad, "create_assistant").update(changes)
    answer = await a._execute_tool(plan_tool(bad))
    assert answer.get("executed") is False and not answer["success"]
    assert answer["attempt"] == 1
    assert [(p["step"], p["field"]) for p in answer["problems"]] == [("create_assistant", field)]
    assert not a.pending_action and not seen.executed and not seen.reviewed and not a.auto_work.state["journal"]
    corrected = await a._execute_tool(plan_tool(course_plan()))
    assert corrected["awaiting_user_confirmation"] and not seen.executed
    assert step_commands(a)["create_assistant"][2]["system_prompt"] == PROMPT


@pytest.mark.asyncio
@pytest.mark.parametrize("changes,field", [
    ({"id": 13}, "id"),
    ({"when": "failure", "after": None}, "after"),
    ({"when": "failure", "after": []}, "after"),
    ({"when": ["failure"]}, "when"),
    ({"when": "failure", "after": "run"}, "after"),
])
async def test_cli_and_structured_steps_agree_on_missing_or_malformed_dependencies(changes, field):
    a, _, _ = agent()
    bad = proposal()
    bad["steps"][1].update(changes)
    with pytest.raises(ValueError) as refusal:
        await a.auto_work.prepare(bad)
    assert field in str(refusal.value).lower()
    assert a.auto_work.rejections == 1
    assert not a.auto_work.task.get("plan") and not a.pending_action
    correct = await a.auto_work.prepare(proposal())
    assert correct["steps"][1]["after"] == "create"


@pytest.mark.asyncio
@pytest.mark.parametrize("report,field", [
    ({"assistant_id": ["7"], "title": "QA"}, "report.assistant_id"),
    ({"assistant_id": True, "title": "QA"}, "report.assistant_id"),
    ({"assistant_id": 7, "title": "  "}, "report.title"),
    ({"assistant_id": 7, "title": "QA", "analysis_id": ""}, "report.analysis_id"),
    ({"assistant_id": 7, "title": "QA", "analysis_id": ["draft"]}, "report.analysis_id"),
    ({"assistant_id": 7, "title": "QA", "analysis_id": "draft"}, "report.analysis_id"),
])
async def test_ambiguous_destinations_require_correction_before_approval(report, field):
    a, seen = moodle_agent()
    answer = await a._execute_tool(plan_tool(course_plan(report=report)))
    assert answer.get("executed") is False and not answer["success"]
    assert [p["field"] for p in answer["problems"]] == [field]
    assert not seen.executed and not seen.reviewed and not a.pending_action
    with pytest.raises(ValueError, match=field):
        await a.auto_work.prepare(proposal(report=report))
    assert a.auto_work.rejections == 2


@pytest.mark.asyncio
async def test_conflicting_spellings_do_not_hide_an_instruction():
    a, seen = moodle_agent()
    bad = course_plan()
    bad["steps"][3]["options"]["system-prompt"] = "Discard the intended instruction"
    answer = await a._execute_tool(plan_tool(bad))
    assert answer.get("executed") is False and not seen.reviewed
    assert answer["problems"][0]["field"] == "options.system-prompt"
    assert not a.pending_action and not seen.executed


@pytest.mark.asyncio
async def test_id_dependency_and_field_messages_are_precise_in_an_extension():
    a, seen = moodle_agent()
    bad = course_plan(extend=True)
    bad["steps"][0]["id"] = "Not an id"
    step(bad, "create_assistant")["after"] = []
    step(bad, "verify")["when"] = "invalid"
    answer = await a._execute_tool(plan_tool(bad))
    assert {(p["step"],p["field"]) for p in answer["problems"]} == {
        ("#1", "id"), ("create_assistant", "after"), ("verify", "when"),
    }
    assert not seen.reviewed and not seen.executed and not a.pending_action

@pytest.mark.asyncio
async def test_an_extension_can_depend_on_an_earlier_approved_step_and_preserves_its_report():
    from tests.test_aac_auto_work import prepare
    a, _, _ = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action("yes")
    previous = a.auto_work.task["plan"]
    step = {"id": "inspect", "operation": "assistant get", "arguments": [7], "when": "failure"}
    extra = {"title": "Look up the assistant if the run fails", "extend": True, "steps": [step]}
    result = await a._execute_tool(plan_tool(extra))
    assert not result["success"] and result["problems"][0]["field"] == "after"
    assert a.auto_work.task["plan"] == previous
    step["after"] = "run"
    result = await a._execute_tool(plan_tool(extra))
    assert result["success"]
    updated = a.auto_work.task["plan"]
    assert updated["report"] == previous["report"]
    assert updated["steps"][-1]["after"] == "run" and updated["steps"][-1]["when"] == "failure"
    assert len(previous["steps"]) == 2 and len(updated["steps"]) == 3
