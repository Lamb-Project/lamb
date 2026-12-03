"""ANA-08, 2 December JAP: pack 2.0 told LEGATUS both to ask which scenario to use, even after Full audit, and to
use any scenario that looked relevant. In English it picked one from the list without asking. The beta keeps one rule."""
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / 'aac-packs' / 'lamb-default' / 'skills' / 'inspect_activity.md'


def test_only_a_selected_scenario_is_used_without_asking():
    text = SKILL.read_text()
    assert 'Even Full audit needs this context choice' in text
    assert 'If a scenario is already relevant, use it without a redundant interview' not in text
    assert 'If the scenario selected for this session is relevant, use it without a redundant interview' in text
    assert 'only in the list is not selected' in text
