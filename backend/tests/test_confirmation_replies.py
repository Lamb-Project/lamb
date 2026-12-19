"""An unambiguous reply decides the pending action. Questions keep the same card."""
from unittest.mock import Mock

import pytest

from lamb.aac.approval_controls import action_id
from lamb.aac.authorization import classify_user_confirmation as classify
from tests.test_aac_legacy import agent, message, turn


@pytest.mark.parametrize("text", [
    "Do you mean the old one?", "Right now?", "Sure about that?", "Is this OK",
    "If I say yes", "OK, wait a minute", "Yes but only the second", "Go back",
    "Please do not go ahead", "yes no", "OK?", "¿Sí?", "sí, pero cambia el curso",
    "si lo borras se pierde", "d'acord?", "Bai, baina azaldu", "ok\nshow the text",
    "No?", "Go ahead?", "yes, do not publish it.", "I said no last time",
])
def test_questions_conditions_and_quoted_words_are_not_decisions(text):
    assert classify(text) == "other"


@pytest.mark.parametrize("text", [
    "ok", "  OK! ", "Yes, please.", "yes, do it", "go ahead", "Yes, publish it.",
    "¡Sí!", "si\u0301", "de acuerdo", "d’acord", "endavant", "fes-ho", "Bai!", "aurrera",
])
def test_short_explicit_approval_remains_available_in_four_languages(text):
    assert classify(text) == "approve"


@pytest.mark.parametrize("text", ["No, do not publish it.", "don't publish it", "No, gracias.", "cancel·la", "ez"])
def test_clear_cancellations_remain_available(text):
    assert classify(text) == "reject"


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_an_edit_waits_for_a_decision_then_bare_ok_executes_once(streaming):
    action = {"command": 'lamb assistant update 42 --description "A change"', "action_key": "assistant.update"}
    a, _, shell = agent([message("Done"), message("No remaining proposal")], pending_action=action)
    old = action_id(action)
    for question in ("Do you mean the old one?", "Right now?", "yes, publish it.", "OK?"):
        answer = await turn(a, streaming, question)
        assert "still waiting for your decision" in answer
        assert action_id(a.pending_action) == old and not a.tool_audit
        shell.execute.assert_not_awaited()
    await turn(a, streaming, "OK")
    await turn(a, streaming, "OK")
    shell.execute.assert_awaited_once_with(action["command"])
    assert a.pending_action is None and len(a.tool_audit) == 1


@pytest.mark.parametrize("reply", ["Yes, publish it!", "Sí, publícalo.", "Sí, publica’l.", "Bai, argitaratu."])
def test_a_named_approval_applies_only_to_the_matching_action(reply):
    assert classify(reply, "assistant.publish") == "approve"
    assert classify(reply, "assistant.unpublish") == "other"
    assert classify(reply, "plan.execute") == "other"


@pytest.mark.asyncio
async def test_a_plan_waits_through_a_question_and_accepts_a_standalone_ok():
    action = {"command": "lamb plan execute", "action_key": "plan.execute", "plan": {"id": "p"}}
    a, _, shell = agent([], pending_action=action)
    a.auto_work = Mock()
    assert await a._resolve_pending_action("Do we need all these steps?") is None
    a.auto_work.approve.assert_not_called()
    assert a.pending_action == action
    await a._resolve_pending_action("ok.")
    a.auto_work.approve.assert_called_once_with(action["plan"])
    shell.execute.assert_not_awaited()
    assert a.pending_action is None
