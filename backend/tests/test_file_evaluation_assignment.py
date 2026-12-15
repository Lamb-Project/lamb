"""The evaluator reads what the students were asked to do, where the teacher chose (#585)."""
from types import SimpleNamespace

import pytest

from lamb.completions import main as completions
from lamb.modules.file_evaluation.evaluator_client import EvaluatorClient, placement_of
from tests.access_key_fixture import open_key

ASSIGNMENT = "Write a short report on tool calling with the output of a real run."


@pytest.fixture
def calls(monkeypatch):
    seen = []

    async def run(request=None, assistant=None, prompt_context=None, **kwargs):
        seen.append({'messages': request['messages'], 'context': prompt_context})
        return {'choices': [{'message': {'content': 'FINAL SCORE: 7'}}]}
    monkeypatch.setattr(completions, 'run_lamb_assistant', run)
    evaluator = SimpleNamespace(id=9, organization_id=3, system_prompt='You are the evaluator of this course.')
    monkeypatch.setattr(completions, 'get_assistant_details', lambda assistant_id: evaluator)
    monkeypatch.setattr(completions, 'parse_plugin_config', lambda details: {})
    monkeypatch.setattr(completions, 'resolve_completion_config', lambda details, config: {})
    from lamb.completions import conversation_state
    monkeypatch.setattr(conversation_state.PromptContext, 'prepare',
                        lambda self, assistant, config: SimpleNamespace(system_prompt=self.system_prompt or assistant.system_prompt))
    return seen


@pytest.mark.asyncio
async def test_in_the_instructions_the_assignment_follows_the_evaluators_own(calls):
    assert (await EvaluatorClient.evaluate_text('My report.', 9, ASSIGNMENT, 'system_prompt', key=open_key()))['success']
    sent = calls[-1]
    assert sent['messages'] == [{'role': 'user', 'content': 'My report.'}]   # the template stays the input alone (#577)
    assert sent['context'].system_prompt == ('You are the evaluator of this course.\n\n'
                                             'ASSIGNMENT (what the students were asked to do):\n' + ASSIGNMENT)
    assert (sent['context'].assistant_id, sent['context'].organization_id) == (9, 3)


@pytest.mark.asyncio
async def test_before_the_submission_the_instructions_are_untouched(calls):
    await EvaluatorClient.evaluate_text('My report.', 9, ASSIGNMENT, 'submission', key=open_key())
    sent = calls[-1]
    assert sent['context'] is None
    assert sent['messages'][0]['content'] == ('ASSIGNMENT (what the students were asked to do):\n' + ASSIGNMENT
                                              + '\n\nSUBMISSION:\nMy report.')


@pytest.mark.asyncio
@pytest.mark.parametrize('assignment,placement', [(ASSIGNMENT, 'none'), ('', 'system_prompt'), ('   ', 'submission')])
async def test_not_sent_or_empty_is_the_earlier_behaviour(calls, assignment, placement):
    await EvaluatorClient.evaluate_text('My report.', 9, assignment, placement, key=open_key())
    assert calls[-1] == {'messages': [{'role': 'user', 'content': 'My report.'}], 'context': None}


def test_an_activity_created_before_keeps_the_earlier_behaviour():
    assert placement_of({}) == 'none' and placement_of({'assignment_to_evaluator': 'anything'}) == 'none'
    assert placement_of({'assignment_to_evaluator': 'submission'}) == 'submission'


def test_a_new_activity_starts_with_the_instructions():
    from lamb.modules.file_evaluation import module
    fields = {f.name: f for f in module.get_setup_fields()}
    options = [o['value'] for o in fields['assignment_to_evaluator'].options]
    assert options[0] == 'system_prompt' and set(options) == {'system_prompt', 'submission', 'none'}
