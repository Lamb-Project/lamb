"""ANA-08, 2 December JAP: pack 2.0 told LEGATUS both to ask which scenario to use, even after Full audit, and to
use any scenario that looked relevant. In English it picked one from the list without asking. The beta keeps one rule."""
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / 'aac-packs' / 'lamb-default' / 'skills' / 'inspect_activity.md'


def test_only_a_selected_scenario_is_used_without_asking():
    text = SKILL.read_text()
    assert 'Even Full audit needs this context choice' in text
    assert 'If a scenario is already relevant, use it without a redundant interview' not in text
    assert 'Use a relevant scenario selected for this session' in text
    assert 'only in the list is not selected' in text


def test_zero_and_source_failures_have_different_next_actions():
    text = SKILL.read_text()
    assert 'Empty activity produces an honest no-activity report' not in text
    assert 'every applicable source was read' in text and 'total_conversations' in text
    assert 'source_status' in text and 'overall total is unknown' in text
    assert 'If analysis-context fails' in text and 'do not prepare a report' in text


def test_an_interruption_or_a_new_test_request_does_not_repeat_the_analysis():
    text = SKILL.read_text()
    assert 'read the saved report first' in text and 'same receipt' in text
    assert 'separate request to run all saved tests' in text
    assert 'lamb test run ASSISTANT_ID' in text and 'batch approval' in text
    assert 'Never perform proposed teaching changes automatically' in text


def test_a_focused_question_does_not_choose_the_scenario():
    # JAP. A maths-only request was read with the selected Spanish hotel scenario.
    text = SKILL.read_text()
    assert 'or the selected scenario is unrelated' not in text
    assert 'A focused question settles the dimensions only' in text
    assert 'lamb learning-scenario selected current' in text
    assert 'Wait for the teacher before reading any conversation' in text
    assert 'If the teacher chose general analysis, use --scenario none' in text


def test_selecting_a_scenario_does_not_authorize_a_full_audit():
    # A maths scenario with a broad request was treated as a six-dimension audit.
    text = SKILL.read_text()
    before = text.split("## Before a new teaching analysis")[1].split("## Who wrote")[0]
    assert "A selected scenario settles the context only" in before
    assert "General analysis without a scenario also leaves the focus open" in before
    assert "Which focus would help" in before and "Full audit" in before
    assert "Wait for both choices" in before and "Never default to Full audit" in before
    assert "without a redundant interview" not in before


def test_working_without_a_scenario_does_not_open_scenario_management():
    from lamb.aac.pack_loader import installed_lines, load_pack
    from lamb.aac.skill_routing import select_workflow

    pack = load_pack(version=installed_lines()["beta"])
    state = {"skill_id": "inspect-activity", "active_snapshot": "current",
             "context": {"assistant_id": "18", "language": "English"},
             "brief": {"layers": ["creator"]}}
    for reply in ("I choose general analysis without a scenario.",
                  "Continue without the learning scenario.",
                  "Prefiero seguir sin un escenario.",
                  "Continuem sense escenari.",
                  "Ikaskuntza-eszenatokirik gabe."):
        assert select_workflow(reply, state, pack) is None, reply

    for request in ("Create a scenario", "Edit my learning scenario",
                    "Editar mi escenario", "Edita el meu escenari",
                    "Ikaskuntza-eszenatokia sortu"):
        assert select_workflow(request, state, pack)[0] == "manage-learning-scenarios", request
    assert select_workflow("List test scenarios for assistant 18", state, pack)[0] == "test-and-evaluate"
    free = {"context": {}, "brief": state["brief"]}
    assert select_workflow("Analyse this activity without a scenario", free, pack)[0] == "inspect-activity"
