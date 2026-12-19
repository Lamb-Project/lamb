"""What reaches the teacher for approval, and what the active workflow sees after a read."""
import copy
import json
import shlex

import pytest

from lamb.aac.pack_loader import load_pack
from tests.test_aac_auto_work import agent, prepare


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
        assert note == a.pack.data("routing.yaml")["ACTIVITY_SCOPE_NOTE"]
        assert "Full audit" in note and "ordinary content" not in note
    assert model == original
