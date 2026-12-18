"""Evaluator guidance, the shell write and the assembled assessment request."""
import json
import shlex
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from lamb.aac.authorization import ActionAuthorizer
from lamb.aac.liteshell.shell import LiteShell
from lamb.aac.pack_loader import WORKSPACE, allowed_skills, load_pack, packs_root, read_pack
from lamb.aac.skill_loader import load_skill
from lamb.aac.skill_routing import select_workflow
from lamb.modules.file_evaluation.evaluator_client import EvaluatorClient
from tests.test_rubric_in_system_prompt import RUBRIC, assembled, assistant


@pytest.fixture
def pack():
    return read_pack(packs_root() / WORKSPACE)


def route(message, pack):
    selected = select_workflow(message, {'context': {}, 'brief': {'layers': ['creator']}}, pack)
    return selected[0] if selected else None


@pytest.mark.parametrize('message', [
    'I need an evaluator for lab 3. Students must show a real run.',
    'Create an evaluator assistant with a rubric for Supervised Assessment.',
    'Help me design an assistant that grades lab 3 submissions.',
    'Check my grading assistant for this activity.',
    'Quiero un asistente evaluador para la práctica 2 de Moodle.',
    'Necesito una evaluadora con una rúbrica para Evaluación supervisada.',
    'Em cal un avaluador per al lliurament del laboratori 3.',
    'Crea un assistent que avaluï informes amb rúbrica.',
    'Ebaluazio gainbegiratua egiteko laguntzaile ebaluatzaile bat sortu.',
    'Hirugarren praktikarako ebaluatzaile bat behar dut.',
])
def test_design_request_takes_precedence_over_generic_creation_or_rubric(message, pack):
    assert route(message, pack) == 'design-evaluator'


@pytest.mark.parametrize('message', [
    'Do not create an evaluator for lab 3.',
    'Grade this submission for me.',
    'What does Supervised Assessment mean?',
    'How do I submit a file to Supervised Assessment?',
    'How many submissions did I get this week?',
    'Create a rubric for class presentations.',
    'Evaluate the response from assistant 71.',
    'Create a study assistant for the geology course.',
    'Muestra los criterios de la rúbrica.',
    'Vull revisar els lliuraments pendents.',
])
def test_read_grade_and_generic_requests_do_not_select_the_design_recipe(message, pack):
    assert route(message, pack) != 'design-evaluator'


def test_design_works_offline_and_never_grants_authority(pack):
    assert 'design-evaluator' in allowed_skills(pack, ['creator'], integrations=())
    assert load_pack({'pack_line': 'beta', 'pack_dev_mode': False}).version == load_pack().version
    routing = pack.data('routing.yaml')
    capabilities = routing['CAPABILITIES']['design-evaluator']
    assert routing['DEFAULT_SKILL']['moodle.assign.statement'] == 'design-evaluator'
    assert routing['DEFAULT_SKILL']['rubric.create'] == 'manage-rubric'
    assert not {'moodle.assign.status', 'moodle.assign.grade', 'moodle.assign.submissions', 'assistant.publish'}.intersection(capabilities)
    for command in ('assistant.create', 'assistant.update', 'rubric.create', 'rubric.update'):
        assert command in capabilities and ActionAuthorizer().check(command) == 'ask'
    prompt = load_skill('design-evaluator', {'language': 'Catalan'}, pack.skills_dir)['prompt']
    for phrase in ('exact statement', 'three to five', 'grading policy', 'teacher review',
                   'moodle assign statement', 'invented submissions', '{user_input}', 'Catalan'):
        assert phrase in prompt
    assert 'FINAL SCORE' not in prompt and '{context}' not in prompt


@pytest.mark.anyio
async def test_exact_assignment_and_only_one_dynamic_rubric_through_shell():
    statement = "Run the tokenizer. Include the command, output and one explanation of the count."
    policy = "Retain decimals. Give no evidence credit without output."
    examples = ("Both present → I can reproduce the count.\n"
                "Count alone → Show me the command and output.\n"
                "Run alone → Which part of the input explains this count?")
    instructions = "You are the course teaching assistant. Give direct feedback in English.\n" + '\n'.join(
        (statement, policy, examples))
    shell = LiteShell('', '', 'teacher@example.test', organization_id=1, user_id=7)
    shell._http_client = SimpleNamespace(get=AsyncMock(return_value=RUBRIC), post=AsyncMock(return_value={'id': 42}))
    result = await shell.execute(
        'lamb assistant create "Lab 3" --system-prompt ' + shlex.quote(instructions)
        + ' --prompt-processor simple_augment --rag-processor rubric_rag --rubric-id r1'
          ' --rubric-format markdown --prompt-template "{user_input}"')
    assert result.success, result.error
    shell._http_client.get.assert_awaited_once_with('/creator/rubrics/r1')
    body = shell._http_client.post.call_args.kwargs['json']
    assert body['system_prompt'] == instructions and body['prompt_template'] == '{user_input}'
    evaluator = assistant(body['prompt_template'], body['system_prompt'])
    evaluator.metadata = body['metadata']
    assert json.loads(evaluator.metadata)['rubric_id'] == 'r1'
    for sample in ['Tokenizer output: 9. Punctuation explains the count.', 'I got 9.', 'No run.']:
        messages, _ = assembled(evaluator, sample)
        system = messages[0]['content']
        assert system.startswith(instructions) and system.count(statement) == 1
        assert system.count('Shows the output of the run') == 1
        assert system.index(examples) < system.index('Shows the output of the run') < system.index('FINAL SCORE: N')
        assert messages[1] == {'role': 'user', 'content': sample}
    reply = "Evidence 3/4. The explanation is incomplete.\nFINAL SCORE: 7.5"
    assert EvaluatorClient._extract_score_and_feedback(reply)['score'] == 7.5


def test_feedback_scope_and_trial_offer_survive_a_workflow_change(pack):
    # Saving the new rubric and checking the assistant can switch workflows.
    # These two teacher checkpoints must remain in the session instructions.
    persona = " ".join(pack.text("persona.md").split())
    design = " ".join(load_skill("design-evaluator", {"language": "English"}, pack.skills_dir)["prompt"].split())
    assert "ask which situations" in persona and "after saving the evaluator" in persona
    assert "offer a short test" in persona and "invented" in persona
    assert "even if the wording suggests" in design
    assert "before saving" in design and "first reply after saving" in design


def test_feedback_conditions_travel_from_design_to_testing(pack):
    context = {"assistant_id": "42", "language": "English"}
    design = load_skill("design-evaluator", context.copy(), pack.skills_dir)["prompt"]
    tests = load_skill("test-and-evaluate", context.copy(), pack.skills_dir)["prompt"]
    for guide in (design, tests):
        prompt = " ".join(guide.split())
        assert "exact words" in prompt
        assert "missing command" in prompt and "missing output" in prompt
        assert "lamb rubric get" in prompt
    assert "before saving" in " ".join(design.split())
    assert "before running" in " ".join(tests.split())
    assert "teacher review" in design


@pytest.mark.asyncio
async def test_bound_rubric_can_be_read_during_tests_without_interrupting_the_batch(pack):
    from unittest.mock import call
    from tests.test_aac_legacy import agent, message, tool, turn

    commands = ["lamb assistant get 42", "lamb rubric get r1", "lamb test cases 42"]
    a, _, shell = agent([
        message(tools=[tool(command, ident=f"lookup-{i}") for i, command in enumerate(commands)]),
        message("Here is what changed."),
    ])
    a.pack = pack
    a.skill_state = {"context": {"assistant_id": 42, "language": "English"},
                     "brief": {"layers": ["creator"], "glossary": pack.data("glossary/en.yaml")}}
    instructions = a.activate_skill("test-and-evaluate")
    a.conversation.append({"role": "user", "content": "[System: Workflow instructions]\n" + instructions})
    await turn(a, False, "Compare the evaluator with my new examples before running them.")
    assert shell.execute.await_args_list == [call(command) for command in commands]
    assert a.skill_state["skill_id"] == "test-and-evaluate" and a.pending_action is None
    caps = pack.data("routing.yaml")["CAPABILITIES"]["test-and-evaluate"]
    assert not {"assistant.update", "rubric.update", "moodle.assign.grade"}.intersection(caps)
    assert ActionAuthorizer().check("assistant.update") == "ask"


@pytest.mark.anyio
async def test_correcting_when_to_say_a_phrase_preserves_the_grade_rule_and_binding():
    # The teacher used the same sentence for two situations. Changing
    # a test expectation alone would leave the evaluator unchanged.
    statement = "Include the command, output and an explanation of the count."
    phrase = "Show me the real output so I can check the count."
    policy = "Give no evidence credit without output. Keep decimals."
    initial = f"{statement}\n{policy}\nWhen output is missing, say exactly “{phrase}”"
    corrected = f"{statement}\n{policy}\nWhen the command or output is missing, say exactly “{phrase}”"
    current = {"id": 42, "name": "Lab 3", "system_prompt": initial, "prompt_template": "{user_input}",
               "metadata": json.dumps({"rag_processor": "rubric_rag", "rubric_id": "r1", "rubric_format": "markdown"})}
    shell = LiteShell("", "", "teacher@example.test", organization_id=1, user_id=7)
    shell._http_client = SimpleNamespace(get=AsyncMock(return_value=current), put=AsyncMock(return_value={"id": 42}))
    result = await shell.execute("lamb assistant update 42 --system-prompt " + shlex.quote(corrected))
    assert result.success, result.error
    body = shell._http_client.put.call_args.kwargs["json"]
    assert body["system_prompt"] == corrected and body["prompt_template"] == "{user_input}"
    assert json.loads(body["metadata"]) == json.loads(current["metadata"])
    evaluator = assistant(body["prompt_template"], body["system_prompt"])
    evaluator.metadata = body["metadata"]
    for sample in ("Run tokenize. Output 2. Two words.", "Output 2.", "I enjoyed the lab."):
        messages, _ = assembled(evaluator, sample)
        system = messages[0]["content"]
        assert system.startswith(corrected) and initial not in system
        assert system.count(statement) == system.count(phrase) == system.count(policy) == 1
        assert system.count("Shows the output of the run") == system.count("FINAL SCORE: N") == 1
        assert messages[1] == {"role": "user", "content": sample}
