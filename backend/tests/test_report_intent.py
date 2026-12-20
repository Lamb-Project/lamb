"""An existing report can supply context. It never grants permission to apply changes."""
import pytest

from lamb.aac.skill_routing import select_workflow
from tests.test_aac_saved_report_followup import pack, state


@pytest.mark.parametrize("reply", [
    "Apply your report and run eleven tests.",
    "Apply the recommendations in your report and test the assistant.",
    "Use your report to update this tutor and run three tests.",
    "Aplica tu informe y haz once pruebas.",
    "Aplica les recomanacions del teu informe i fes onze proves.",
    "Aplikatu zure txostena eta egin hamaika proba.",
])
def test_follow_the_existing_report_before_preparing_changes(pack, reply):
    key, ctx = select_workflow(reply, state(), pack)
    assert key == "inspect-activity" and ctx["assistant_id"] == "7"
    unlinked = select_workflow(reply, state(None), pack)
    assert not unlinked or unlinked[0] != "inspect-activity"


@pytest.mark.parametrize("reply", [
    "Do not apply your report. Run the tests.",
    "Apply your report.pdf to this assistant.",
    "Use your report from the gradebook.",
    "Run tests and save your report.",
    "Apply your report on Moodle.",
    "Aplica tu informe de notas.",
    "Aplica el teu informe de proves.",
    "Ez aplikatu zure txostena.",
])
def test_attachment_grades_tests_and_negated_replies_do_not_request_activity_reports(pack, reply):
    choice = select_workflow(reply, state(), pack)
    assert not choice or choice[0] != "inspect-activity"
