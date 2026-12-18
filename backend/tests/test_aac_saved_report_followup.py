"""Follow a saved analysis across LEGATUS guides without treating a read as approval (#557)."""
from unittest.mock import call

import pytest

from lamb.aac.pack_loader import WORKSPACE, packs_root, read_pack
from lamb.aac.skill_routing import select_workflow
from tests.test_aac_auto_work import agent as auto_agent
from tests.test_aac_legacy import agent, message, tool, turn
from tests.test_aac_structured_plans import plan_tool

REQUEST = "Make the changes your last report suggests to this assistant, and then run eleven additional tests on it."
REPORT_ID = "176747e4-e0f3-4848-b723-664459b63bd2"


@pytest.fixture
def pack():
    return read_pack(packs_root() / WORKSPACE)


def state(assistant=7):
    context = {"language": "English"}
    if assistant is not None:
        context["assistant_id"] = assistant
    return {"context": context, "brief": {"layers": ["creator"]}}


@pytest.mark.parametrize("request_text", [
    REQUEST,
    "Read the most recent saved activity analysis report for this assistant. Propose an update and eleven tests.",
    "Compare this assistant's latest saved report with the previous one.",
    "Update the assistant using the last activity report and run two tests.",
    "Aplica las recomendaciones de tu último informe y haz tres pruebas.",
    "Millora l'assistent amb l'últim informe i fes dues proves.",
    "Erabili azken txostena laguntzailea hobetzeko eta egin bi proba.",
])
def test_saved_report_precedes_edits_and_tests(pack, request_text):
    skill, context = select_workflow(request_text, state(), pack)
    assert skill == "inspect-activity"
    assert context["assistant_id"] == "7"


@pytest.mark.parametrize("request_text", [
    "Run the tests and save a report.",
    "Show me the last test report.",
    "Run tests based on the last report about grades.",
    "Ignore this assistant. Do not fetch the last report.",
    "Use the last report of another assistant.",
    "Show me the latest Moodle grade report.",
    "Use the last report from the test suite.",
    "Test my assistant with the file 'Quarterly report.pdf'.",
    "Summarize last report.pdf.",
    "Ez irakurri azken txostena.",
    "Ez irakurri azken jarduera-txostena.",
    "Read the last report in the course gradebook.",
])
def test_unrelated_or_negated_requests_do_not_select_analysis(pack, request_text):
    selected = select_workflow(request_text, state(), pack)
    assert not selected or selected[0] != "inspect-activity"


def test_report_selection_does_not_override_role_or_active_snapshot(pack):
    user = state()
    user["brief"]["layers"] = []
    assert select_workflow(REQUEST, user, pack) is None
    active = dict(state(), skill_id="inspect-activity", active_snapshot="already-loaded")
    assert select_workflow(REQUEST, active, pack) is None


def test_an_unlinked_report_does_not_invent_a_target(pack):
    assert select_workflow("Read the last report.", state(None), pack) is None
    skill, context = select_workflow("Use the last report to edit assistant 19 and run tests.", state(None), pack)
    assert (skill, context["assistant_id"]) == ("inspect-activity", "19")


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_mixed_read_batch_does_not_lose_the_report_after_loading_tests(pack, streaming):
    # The observed model loaded the test guide again, then put the report
    # list and the test history in one response. A guide switch used to
    # interrupt the list and invalidate the rest of that response.
    commands = [
        "lamb assistant get 7", "lamb analytics reports 7", "lamb test cases 7",
        "lamb test runs 7 --limit 100", "lamb test evaluations 7",
    ]
    detail = f"lamb analytics report 7 {REPORT_ID}"
    a, _, shell = agent([
        message(tools=[tool("lamb skill load test-and-evaluate --assistant 7 --language en")]),
        message(tools=[tool(command, ident=f"read-{i}") for i, command in enumerate(commands)]),
        message(tools=[tool(detail, ident="detail")]),
        message("Ready for review"),
    ])
    a.pack = pack
    a.skill_state = state()
    a.skill_state["brief"]["glossary"] = pack.data("glossary/en.yaml")
    selected = select_workflow(REQUEST, a.skill_state, pack)
    instructions = a.activate_skill(*selected, reason="user_turn")
    a.conversation.append({"role": "user", "content": "[System: Workflow instructions]\n" + instructions})
    await turn(a, streaming, REQUEST)
    assert shell.execute.await_args_list == [call(command) for command in [*commands, detail]]
    assert a.pending_action is None
    assert a.skill_state["skill_id"] == "test-and-evaluate"
    # This exception to reloading a guide is limited to this assistant and
    # these two reads. A new target and any write still use normal routing.
    switched = await a._execute_tool(tool("lamb analytics reports 19"))
    assert switched["skill_loaded"] and not switched["success"]
    assert shell.execute.await_count == len(commands) + 1
    assert a.skill_state["context"]["assistant_id"] == "19"


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["no", "yes"])
async def test_report_approval_never_covers_an_edit_or_eleven_additional_runs(decision):
    a, http, _ = auto_agent()
    before, save = http.get, http.post
    report_path = f"/creator/analytics/assistant/7/analysis-reports/{REPORT_ID}"
    saved = []

    async def get(path, **kwargs):
        if path == report_path:
            return saved[0] if saved else {"id": REPORT_ID, "evidence": []}
        return await before(path, **kwargs)

    async def post(path, json=None, **kwargs):
        if path == report_path:
            saved.append({**json, "id": REPORT_ID, "assistant_id": 7,
                          "destination": {"resource": "assistant", "id": "7", "tab": "analysis"}})
            return saved[0]
        return await save(path, json=json, **kwargs)

    http.get, http.post = get, post
    initial = {"title": "Save findings", "report": {"title": "Analysis", "assistant_id": "7", "analysis_id": REPORT_ID},
               "steps": [{"id": "read", "title": "Read", "operation": "assistant get", "arguments": [7]}]}
    assert (await a._execute_tool(plan_tool(initial)))["awaiting_user_confirmation"]
    await a._resolve_pending_action("yes")
    assert (await a._execute_tool(tool("lamb plan execute")))["success"]
    assert (await a._execute_tool(tool('lamb report save --content "Ask for evidence."')))["success"]
    assert (await a._execute_tool(tool("lamb plan finish")))["success"]
    assert len(saved) == 1
    report = await a._execute_tool(tool(f"lamb analytics report 7 {REPORT_ID}"))
    assert report["data"]["content"] == "Ask for evidence."
    steps = [{"id": "edit", "title": "Ask for evidence", "operation": "assistant update",
              "arguments": [7], "options": {"system_prompt": "Ask for evidence."}}]
    for i in range(11):
        steps.extend([
            {"id": f"case{i}", "title": f"Save case {i}", "operation": "test add", "after": "edit",
             "arguments": [7, f"Question {i}"], "options": {"message": f"Claim {i}", "expected": "Ask for evidence"}},
            {"id": f"run{i}", "title": f"Check case {i}", "operation": "test run", "after": f"case{i}",
             "arguments": [7], "options": {"case": {"ref": f"case{i}.id"}}},
        ])
    proposal = {"title": "Check the proposed change", "steps": steps, "assistant_calls": 11,
                "tool_estimate": len(steps), "evaluate": False}
    reply = await a._execute_tool(plan_tool(proposal))
    assert reply.get("awaiting_user_confirmation"), reply
    assert a.pending_action["plan"]["assistant_calls"] == 11
    assert http.assistant["system_prompt"] == "Original" and not http.cases and http.calls == 0
    await a._resolve_pending_action(decision)
    result = await a._execute_tool(tool("lamb plan execute"))
    if decision == "no":
        assert not result["success"]
        assert http.assistant["system_prompt"] == "Original" and not http.cases and http.calls == 0
    else:
        assert result["success"], result
        assert http.assistant["system_prompt"] == "Ask for evidence."
        assert len({run["id"] for run in http.runs}) == http.calls == 11
