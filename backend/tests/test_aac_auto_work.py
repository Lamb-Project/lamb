"""Task approval, exact grants, persistence and accounting without provider calls."""
import copy
import json
import shlex
from types import SimpleNamespace as N

import pytest
from lamb.aac.agent.loop import AgentLoop
from lamb.aac.auto_work import AutoWork, signature, substitute
from lamb.aac.approval_controls import action_id, validate_decision
from lamb.aac.liteshell.shell import LiteShell
from lamb.aac.resource_names import choose, resolve


def tool(command):
    return N(id='fixture-call', function=N(name='execute_command', arguments=json.dumps({'command': command})))


class HTTP:
    def __init__(self):
        self.cases, self.runs, self.evaluations, self.calls = [], [], [], 0
        self.assistant = {'id': 7, 'name': '7_prova_carles', 'system_prompt': 'Original', 'description': '',
                          'prompt_template': '', 'RAG_Top_k': 3, 'RAG_collections': '', 'metadata': '{}'}
        self.fail = False

    async def get(self, path, **kwargs):
        if path.endswith('/get_assistants'): return {'assistants': [self.assistant], 'total_count': 1}
        if path.endswith('/shared-with-me'): return []
        if path.endswith('/get_assistant/7'): return dict(self.assistant)
        if path.endswith('/snapshot'): return {'fields': dict(self.assistant), 'revision': signature(self.assistant)}
        if path.endswith('/scenarios'): return copy.deepcopy(self.cases)
        if path.endswith('/runs'): return copy.deepcopy(self.runs)
        raise ValueError(path)

    async def put(self, path, json=None, **kwargs):
        self.assistant.update(json or {})
        return {'success': True}

    async def post(self, path, json=None, **kwargs):
        body = json or {}
        if path.endswith('/scenarios'):
            case = {'id': 'case_' + str(len(self.cases) + 1), 'assistant_id': 7, **body}
            self.cases.append(case)
            return dict(case)
        if path.endswith('/tests/run'):
            self.calls += 1
            if self.fail:
                self.fail = False
                raise ValueError('Synthetic provider failure')
            run = {'id': 'run_' + str(len(self.runs) + 1), 'assistant_id': 7,
                   'scenario_id': body['scenario_id'], 'response': 'Synthetic answer'}
            self.runs.append(run)
            return dict(run)
        if path.endswith('/evaluate'):
            self.evaluations.append(body)
            return {'id': 'evaluation_' + str(len(self.evaluations))}
        if path.endswith('/completions'):
            self.calls += 1
            return {'choices': [{'message': {'content': 'Synthetic answer'}}]}
        raise ValueError(path)


def agent():
    shell = LiteShell('unused', 'fixture-token', 'teacher@example.test', 1, user_id=2, session_id='fixture')
    http = HTTP()
    shell._http_client = http
    shell.model_result = lambda command, payload: payload
    a = AgentLoop(shell, None, 'fixture', skill_state={'execution': {'mode': 'auto'}}, session_id='fixture')
    a.required_skill = lambda *args: None
    a.auto_work = AutoWork(a)
    shell.knowledge['auto_work'] = a.auto_work
    snapshots = []
    a.checkpoint = lambda: snapshots.append(copy.deepcopy(a.skill_state))
    return a, http, snapshots


def proposal(**overrides):
    return {'title': 'Test and report', 'steps': [
        {'id': 'create', 'title': 'Save a case', 'command': 'lamb test add 7 Normal --message hello --expected greeting'},
        {'id': 'run', 'title': 'Run it', 'command': 'lamb test run 7 --case @create.id', 'after': 'create'}],
        'assistant_calls': 10, 'tool_estimate': 8, 'evaluate': True,
        'report': {'title': 'Test report', 'assistant_id': '7'}, **overrides}


async def prepare(a, payload):
    return await a._execute_tool(tool('lamb plan prepare --json ' + shlex.quote(json.dumps(payload))))


@pytest.mark.asyncio
async def test_one_approval_covers_creation_run_evaluation_and_report():
    a, h, saved = agent()
    result = await prepare(a, proposal())
    assert result['awaiting_user_confirmation'] and not h.cases
    await a._resolve_pending_action('yes')
    result = await a._execute_tool(tool('lamb plan execute'))
    assert result['success'], result
    assert len(h.cases) == len(h.runs) == 1 and not a.pending_action
    result = await a._execute_tool(tool('lamb test evaluate run_1 7 good --notes Evidence'))
    assert result['success'] and not a.pending_action
    assert h.evaluations[0]['evaluator'] == 'legatus'
    result = await a._execute_tool(tool('lamb report save --content "One actual result"'))
    assert result['success'] and not a.pending_action
    assert result['data']['run_ids'] == ['run_1']
    result = await a._execute_tool(tool('lamb plan finish'))
    assert result['success'] and a.auto_work.task['status'] == 'completed'
    assert a.auto_work.task['calls'] == h.calls == 1
    assert any(s['execution']['journal'][0]['status'] == 'running' for s in saved if s['execution']['journal'])


@pytest.mark.asyncio
@pytest.mark.parametrize('evaluate', [
    'lamb test evaluate run_1 7 good', 'lamb test evaluate run_1 good 7'])
async def test_the_plan_counts_an_evaluation_in_every_argument_order(evaluate):
    # JAP DEMO-07, 2 December: evaluations written RUN VERDICT ASSISTANT were saved but never counted,
    # so the report and plan finish were refused for runs that already had an evaluation.
    a, h, _ = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    assert (await a._execute_tool(tool('lamb plan execute')))['success']
    result = await a._execute_tool(tool(evaluate))
    assert result['success'] and not a.pending_action, result
    assert a.auto_work.task['plan']['evaluated'] == ['run_1']
    assert (await a._execute_tool(tool('lamb report save --content Final')))['success']
    assert (await a._execute_tool(tool('lamb plan finish')))['success']


@pytest.mark.asyncio
async def test_the_older_order_does_not_cover_another_assistant():
    a, h, _ = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    await a._execute_tool(tool('lamb plan execute'))
    assert (await a._execute_tool(tool('lamb test evaluate run_1 good 8')))['awaiting_user_confirmation']
    assert not h.evaluations and a.auto_work.task['plan']['evaluated'] == []


@pytest.mark.asyncio
async def test_concrete_plan_does_not_approve_other_writes_or_other_runs():
    a, h, _ = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    assert (await a._execute_tool(tool('lamb assistant update 7 --system-prompt unrelated')))['awaiting_user_confirmation']
    assert h.assistant['system_prompt'] == 'Original'
    a.pending_action = None
    assert (await a._execute_tool(tool('lamb test evaluate foreign_run 7 good')))['awaiting_user_confirmation']
    assert not h.evaluations


@pytest.mark.asyncio
async def test_read_plan_has_no_approval_and_can_use_more_than_ten_tools():
    a, _, _ = agent()
    steps = [{'id': 'read_' + str(i), 'command': 'lamb assistant get 7'} for i in range(12)]
    result = await prepare(a, {'title': 'Inspect', 'steps': steps})
    assert result['success'] and not a.pending_action
    result = await a._execute_tool(tool('lamb plan execute'))
    assert result['success'] and all(s['status'] == 'completed' for s in result['data']['steps'])
    assert a.auto_work.task['tools'] == 12 and a.auto_work.task['calls'] == 0


@pytest.mark.asyncio
async def test_calls_nine_ten_eleven_and_resumption_keep_allowance():
    a, h, _ = agent()
    for _ in range(10):
        result = await a._execute_tool(tool('lamb assistant chat 7 --message hello'))
        assert result['success'] and not a.pending_action, result
    assert a.auto_work.task['calls'] == 10
    a.auto_work = AutoWork(a)  # restored request boundary; no reset
    a.shell.knowledge['auto_work'] = a.auto_work
    result = await a._execute_tool(tool('lamb assistant chat 7 --message eleventh'))
    assert result['awaiting_user_confirmation'] and a.pending_action['call_limit'] == 11
    assert h.calls == 10
    await a._resolve_pending_action('yes')
    assert h.calls == a.auto_work.task['calls'] == 11


@pytest.mark.asyncio
async def test_larger_approved_plan_does_not_pause_at_eleven():
    a, h, _ = agent()
    steps = [{'id': f'call_{i}', 'command': 'lamb assistant chat 7 --message hello'} for i in range(12)]
    await prepare(a, {'title': 'Twelve calls', 'steps': steps, 'assistant_calls': 12})
    assert a.pending_action
    await a._resolve_pending_action('yes')
    await a._execute_tool(tool('lamb plan execute'))
    assert h.calls == 12 and not a.pending_action


@pytest.mark.asyncio
async def test_test_batch_freezes_cases_and_approves_cost_together():
    a, h, _ = agent()
    h.cases = [{'id': f'case_{i}', 'title': str(i)} for i in range(11)]
    result = await a._execute_tool(tool('lamb test run 7'))
    assert result['awaiting_user_confirmation'] and a.pending_action['call_limit'] == 11
    h.cases.append({'id': 'late_case', 'title': 'Added after approval was prepared'})
    await a._resolve_pending_action('yes')
    assert h.calls == 11 and len(h.runs) == 11 and a.auto_work.task['calls'] == 11
    assert not any(r['scenario_id'] == 'late_case' for r in h.runs)


@pytest.mark.asyncio
async def test_retry_branch_runs_without_second_approval():
    a, h, _ = agent()
    p = proposal()
    p['steps'].append({'id': 'retry', 'title': 'Retry once', 'command': 'lamb test run 7 --case @create.id', 'after': 'run', 'when': 'failure'})
    await prepare(a, p)
    await a._resolve_pending_action('yes')
    h.fail = True
    result = await a._execute_tool(tool('lamb plan execute'))
    assert [s['status'] for s in result['data']['steps']] == ['completed', 'failed', 'completed']
    assert h.calls == 2 and not a.pending_action


@pytest.mark.asyncio
async def test_rejected_or_stale_plan_does_not_execute():
    a, h, _ = agent()
    await prepare(a, proposal())
    original = action_id(a.pending_action)
    a.pending_action['plan']['assistant_calls'] = 11
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        validate_decision({'pending_action': a.pending_action}, {'approval': {'action_id': original, 'decision': 'approve'}})
    await a._resolve_pending_action('no')
    assert not h.cases
    assert not (await a._execute_tool(tool('lamb plan execute')))['success']


@pytest.mark.asyncio
async def test_journal_preserves_prompt_and_uncertain_write_is_not_repeated():
    a, h, _ = agent()
    await a._execute_tool(tool('lamb assistant update 7 --system-prompt New'))
    await a._resolve_pending_action('yes')
    entry = a.auto_work.state['journal'][-1]
    assert entry['before']['fields']['system_prompt'] == 'Original'
    assert entry['after']['fields']['system_prompt'] == 'New'
    entry['status'] = 'uncertain'
    result = await a.auto_work.execute(entry['command'], confirmed=True)
    assert not result.success and 'uncertain' in result.error
    await a.auto_work.reconcile()
    assert entry['status'] == 'completed'


@pytest.mark.asyncio
async def test_uncertain_plan_does_not_replay_creation_on_resume():
    a, h, _ = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    await a._execute_tool(tool('lamb plan execute'))
    await a._execute_tool(tool('lamb plan execute'))
    assert len(h.cases) == len(h.runs) == 1
    a.auto_work.task['plan']['steps'][0]['status'] = 'uncertain'
    result = await a._execute_tool(tool('lamb plan execute'))
    assert not result['success'] and len(h.cases) == 1


def edit(value):
    return {'title': 'Edit', 'steps': [{'id': 'edit', 'title': 'Edit', 'command': 'lamb assistant update 7 ' + value}]}


async def interrupted_edit(a, h):
    """The change arrives, and its answer does not."""
    put = h.put

    async def lost(*args, **kwargs):
        await put(*args, **kwargs)
        raise ValueError('Request timed out')
    h.put = lost
    await prepare(a, edit('--system-prompt New'))
    await a._resolve_pending_action('yes')
    await a._execute_tool(tool('lamb plan execute'))
    h.put = put
    entry = a.auto_work.state['journal'][-1]
    assert entry['status'] == a.auto_work.task['plan']['status'] == 'uncertain'
    return entry


@pytest.mark.asyncio
@pytest.mark.parametrize('new_task', [False, True])
async def test_a_step_never_takes_the_outcome_of_an_earlier_plan(new_task):
    from lamb.aac.auto_work import task_state
    a, h, _ = agent()
    old = await interrupted_edit(a, h)
    await a._execute_tool(tool('lamb plan cancel'))
    if new_task:
        a.auto_work.state.pop('task')
        task_state(a.skill_state)
    await prepare(a, edit('--description Other'))
    await a._resolve_pending_action('yes')
    await a.auto_work.reconcile()
    step = a.auto_work.task['plan']['steps'][0]
    assert old['status'] == 'completed' and step['status'] == 'pending'

    old['status'] = 'uncertain'
    result = await a._execute_tool(tool('lamb plan execute'))
    step = a.auto_work.task['plan']['steps'][0]
    assert result['success'] and step['status'] == 'completed' and h.assistant['description'] == 'Other'


@pytest.mark.asyncio
async def test_a_step_keeps_its_own_record_when_the_plan_grows():
    a, h, _ = agent()
    entry = await interrupted_edit(a, h)
    plan = a.auto_work.task['plan']
    plan['id'] = 'the-id-of-the-longer-plan'
    await a.auto_work.reconcile()
    assert entry['status'] == plan['steps'][0]['status'] == 'completed' and plan['status'] == 'running'


@pytest.mark.asyncio
async def test_declared_calls_cannot_understate_conditional_steps():
    a, _, _ = agent()
    p = proposal(assistant_calls=0)
    result = await prepare(a, p)
    assert not result['success'] and not a.pending_action


@pytest.mark.parametrize('value', ['prova carles', 'Prova_Carles', 'PROVA-CARLES'])
def test_unique_normalized_name(value):
    assert choose([{'id': 7, 'name': '7_prova_carles'}], value, kind='assistant')['id'] == 7


def test_name_collisions_are_not_silent():
    with pytest.raises(ValueError, match='Ambiguous'):
        choose([{'id': 7, 'name': '7_prova_carles'}, {'id': 8, 'name': '8_prova-carles'}], 'prova carles', kind='assistant')


@pytest.mark.asyncio
async def test_resolver_reads_beyond_first_page():
    async def get(path, **kwargs):
        if path.endswith('shared-with-me'): return []
        offset = kwargs['params']['offset']
        return {'assistants': [{'id': i + 1, 'name': 'prova_carles' if i == 100 else f'unrelated_{i}'}
                               for i in range(offset, min(offset + 100, 101))], 'total_count': 101}
    assert await resolve(N(get=get), 'assistant', 'prova carles') == '101'


def test_result_reference_is_an_identifier_not_injected_command():
    steps = [{'id': 'a', 'status': 'completed', 'result': {'id': '7; lamb assistant delete 8'}}]
    with pytest.raises(ValueError, match='identifier'):
        substitute('lamb assistant get @a.id', steps)


@pytest.mark.parametrize('result', [{'id': 'new-1'}, {'kb_id': 'new-1', 'name': 'Trips'}, {'assistant_id': 'new-1'}])
def test_the_id_of_whatever_a_step_created_can_be_used(result):
    steps = [{'id': 'made', 'status': 'completed', 'result': result}]
    assert substitute('lamb kb add @made.id 5 --all', steps) == 'lamb kb add new-1 5 --all'


def test_a_result_without_an_id_is_still_refused():
    steps = [{'id': 'made', 'status': 'completed', 'result': {'name': 'Trips'}}]
    with pytest.raises(ValueError, match='no reference'):
        substitute('lamb kb get @made.id', steps)


@pytest.mark.asyncio
async def test_role_denial_applies_before_plan_preparation():
    a, h, _ = agent()
    a.shell.allowed_commands = {'plan.prepare', 'assistant.get'}
    result = await prepare(a, proposal())
    assert not result['success'] and not h.cases and not a.pending_action


@pytest.mark.asyncio
async def test_names_are_frozen_even_when_step_contains_result_reference():
    a, h, _ = agent()
    p = proposal()
    p['steps'][1]['command'] = 'lamb test run "prova carles" --case @create.id'
    await prepare(a, p)
    assert a.pending_action['plan']['steps'][1]['command'].startswith('lamb test run 7 ')
    await a._resolve_pending_action('yes')
    assert (await a._execute_tool(tool('lamb plan execute')))['success']
    assert len(h.runs) == 1 and not a.pending_action


@pytest.mark.asyncio
async def test_final_report_requires_completed_steps_and_evaluations():
    a, h, _ = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    assert not (await a._execute_tool(tool('lamb report save --content premature')))['success']
    await a._execute_tool(tool('lamb plan execute'))
    assert not (await a._execute_tool(tool('lamb report save --content unevaluated')))['success']
    await a._execute_tool(tool('lamb test evaluate run_1 7 good --notes Evidence'))
    assert (await a._execute_tool(tool('lamb report save --content Final')))['success']
    with pytest.raises(ValueError, match='final report'):
        await a.auto_work.prepare(proposal(), extend=True)


@pytest.mark.asyncio
async def test_report_waits_only_for_answered_runs_and_names_them():
    """A debug run has no answer and a listing step only reads earlier runs; neither needs an evaluation.
    The refusal names the runs still to evaluate (2 December JAP, DEMO-07)."""
    a, h, _ = agent()
    h.runs.append({'id': 'old_run', 'assistant_id': 7, 'scenario_id': 'case_0', 'response': 'Earlier answer'})
    steps = proposal()['steps'] + [
        {'id': 'debug', 'title': 'Debug it', 'command': 'lamb test run 7 --case @create.id --debug', 'after': 'create'},
        {'id': 'history', 'title': 'List runs', 'command': 'lamb test runs 7'}]
    await prepare(a, proposal(steps=steps))
    await a._resolve_pending_action('yes')
    executed = await a._execute_tool(tool('lamb plan execute'))
    assert executed['success'], executed
    live = h.runs[1]['id']
    assert 'evaluate runs ' + live in executed['data']['next']
    refused = await a._execute_tool(tool('lamb report save --content unevaluated'))
    assert not refused['success'] and live in refused['error'] and 'old_run' not in refused['error']
    assert h.runs[2]['id'] not in refused['error'], 'the debug run is not demanded'
    finish = await a._execute_tool(tool('lamb plan finish'))
    assert not finish['success']
    listed = await a._execute_tool(tool('lamb test evaluate old_run 7 bad'))
    assert listed['awaiting_user_confirmation'], 'the approval does not cover a run a step only listed'
    a.pending_action = None
    debugged = await a._execute_tool(tool(f"lamb test evaluate {h.runs[2]['id']} 7 bad"))
    assert debugged['awaiting_user_confirmation'], 'nor a debug run, which has no answer'
    a.pending_action = None
    assert len(h.evaluations) == 0
    await a._execute_tool(tool(f'lamb test evaluate {live} 7 good --notes Evidence'))
    assert len(h.evaluations) == 1 and not a.pending_action
    saved = await a._execute_tool(tool('lamb report save --content Final'))
    assert saved['success'], saved
    assert saved['data']['run_ids'] == [live]
    assert (await a._execute_tool(tool('lamb plan finish')))['success']


def test_answered_runs_keep_a_step_whose_command_no_longer_parses():
    from lamb.aac.auto_work import answered_runs
    plan = {'evaluated': [], 'steps': [
        {'id': 'odd', 'command': "lamb test run 7 --case 'unclosed", 'result': {'id': 'r1', 'assistant_id': 7, 'scenario_id': 'c'}},
        {'id': 'dbg', 'command': 'lamb test run 7 --case c --debug', 'result': {'id': 'r2', 'assistant_id': 7, 'scenario_id': 'c'}},
        {'id': 'list', 'command': 'lamb test runs 7', 'result': [{'id': 'r3', 'assistant_id': 7, 'scenario_id': 'c'}]}]}
    assert answered_runs(plan) == ['r1']


@pytest.mark.parametrize('option, answered', [('--debug', False), ('--bypass', False), ('-b', False), ('--debug true', False),
                                              ('--debug false', True), ('', True)])
def test_only_a_model_calling_run_has_an_answer(option, answered):
    from lamb.aac.auto_work import answered_runs
    plan = {'evaluated': [], 'steps': [{'id': 'run', 'command': f'lamb test run 7 --case c {option}'.strip(),
                                        'status': 'failed', 'result': {'id': 'r1', 'assistant_id': 7, 'scenario_id': 'c'}}]}
    assert answered_runs(plan) == (['r1'] if answered else [])


@pytest.mark.asyncio
async def test_extension_preserves_grants_and_counts_unexecuted_calls():
    a, h, _ = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    extension = {'title': 'Add a read', 'steps': [{'id': 'read', 'command': 'lamb assistant get 7'}]}
    p = await a.auto_work.prepare(extension, extend=True)
    assert p['evaluate'] and p['report'] and not p['needs_approval']
    assert len(p['steps']) == 3
    a.auto_work.task['calls'] = 10
    with pytest.raises(ValueError, match='cumulative'):
        await a.auto_work.prepare({**extension, 'assistant_calls': 10}, extend=True)


@pytest.mark.asyncio
async def test_cancel_stops_remaining_steps_and_retains_changes():
    a, h, _ = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    await a._execute_tool(tool('lamb plan cancel'))
    assert not (await a._execute_tool(tool('lamb plan execute')))['success']
    assert not h.cases and a.auto_work.task['status'] == 'cancelled'


@pytest.mark.asyncio
async def test_finish_saves_a_verified_resource_destination():
    a, h, _ = agent()
    result = await a._execute_tool(tool('lamb plan finish --resource assistant --id 7 --tab properties'))
    assert result['success']
    assert result['data']['result']['destination'] == {'resource': 'assistant', 'id': '7', 'tab': 'properties'}


@pytest.mark.asyncio
async def test_read_extension_cannot_renew_an_expired_write_grant():
    a, _, _ = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    a.auto_work.task['plan']['expires'] = 0
    with pytest.raises(ValueError, match='expired'):
        await a.auto_work.prepare({'title': 'Read', 'steps': [{'id': 'read', 'command': 'lamb assistant get 7'}]}, extend=True)


@pytest.mark.asyncio
async def test_attached_kb_name_is_frozen_before_plan_approval():
    a, h, _ = agent()
    original = h.get
    async def get(path, **kwargs):
        if path.endswith('/knowledgebases/user'):
            return {'knowledge_bases': [{'id': 9, 'name': 'prova_carles'}]}
        if path.endswith('/knowledgebases/shared'):
            return {'knowledge_bases': []}
        return await original(path, **kwargs)
    h.get = get
    await prepare(a, proposal(steps=[{'id': 'attach', 'command': 'lamb assistant update 7 --rag-collections "prova carles"'}]))
    assert a.pending_action['plan']['steps'][0]['command'] == 'lamb assistant update 7 --rag-collections 9'


@pytest.mark.asyncio
async def test_revoked_history_is_not_exposed_by_model_tools_or_restore_card():
    a, h, _ = agent()
    a.auto_work.state['journal'] = [{'id': 'old', 'command': 'lamb assistant update 7 --system-prompt secret',
                                    'status': 'completed', 'created_at': 1, 'before': {'fields': {'system_prompt': 'secret'}}}]
    original = h.get
    async def get(path, **kwargs):
        if path.endswith('/changes'): return []  # Current resource permission was revoked.
        return await original(path, **kwargs)
    h.get = get
    assert (await a._execute_tool(tool('lamb change list')))['data'] == []
    result = await a._execute_tool(tool('lamb change get old'))
    assert not result['success'] and 'secret' not in json.dumps(result)
    result = await a._execute_tool(tool('lamb change restore old'))
    assert not result['success'] and not a.pending_action and 'secret' not in json.dumps(result)


@pytest.mark.asyncio
async def test_auto_analysis_approval_save_and_readback():
    a, http, snapshots = agent()
    receipt_id = '11111111-1111-4111-8111-111111111111'
    old_get, old_post = http.get, http.post
    saved = []
    async def read(path, **kwargs):
        if '/analysis-reports/' in path:
            return saved[0] if saved else {'id': receipt_id, 'evidence': [{'label': 'Conversation 1', 'chat_id': 'uuid-with-no-model-transcription'}]}
        return await old_get(path, **kwargs)
    async def write(path, json=None, **kwargs):
        if '/analysis-reports/' in path:
            assert json['reviewed_chat_ids'] == ['uuid-with-no-model-transcription']
            result = {'id': receipt_id, 'assistant_id': 7, 'title': json['title'], 'content': json['content'], 'created_at': 1,
                      'destination': {'resource': 'assistant', 'id': '7', 'tab': 'analysis'}}
            saved.append(result)
            return result
        return await old_post(path, json=json, **kwargs)
    http.get, http.post = read, write
    plan = await a.auto_work.prepare(proposal(steps=[{'id': 'read', 'title': 'Read', 'command': 'lamb assistant get 7'}],
        evaluate=False, report={'title': 'Analysis', 'assistant_id': '7', 'analysis_id': receipt_id}))
    assert plan['needs_approval']
    plan['status'] = 'approved'
    a.auto_work.task['plan'] = plan
    await a.auto_work.execute_plan()
    content = '# Findings\n\nEvidence and actions. Literal `\\n` in a code example stays literal.'
    # Exercise JSON decoding through the same shell parser as the model tool.
    from lamb.aac.liteshell.shell import prepare_command
    import shlex
    with pytest.raises(ValueError, match='list of conversation IDs'):
        await a.auto_work.handle('report.save', [], {'json': json.dumps({'content': content, 'reviewed_chat_ids': [42]})})
    assert not saved
    with pytest.raises(ValueError, match='Unknown reviewed label'):
        await a.auto_work.handle('report.save', [], {'json': json.dumps({'content': content, 'reviewed_labels': ['Conversation 9']})})
    command = 'lamb report save --json ' + shlex.quote(json.dumps({'content': content, 'reviewed_labels': ['Conversation 1']}))
    key, args, kwargs, _ = prepare_command(command)
    report = await a.auto_work.handle(key, args, kwargs)
    assert report['destination']['tab'] == 'analysis'
    assert saved[0]['content'] == content
    assert len(saved) == 1


@pytest.mark.asyncio
async def test_a_large_plan_answer_names_the_read_for_each_step_instead_of_a_cut_result():
    """Issue 574: seven inspections do not fit in one result, and LAMB keeps no readable copy of a plan's result."""
    from lamb.aac.result_store import encode, RESULT_BYTES
    a, h, _ = agent()
    old_post = h.post
    async def post(path, json=None, **kwargs):
        if path.endswith('/completions') and (json or {}).get('debug_bypass'):
            messages = [{'role': 'system', 'content': 'Instructions'}, {'role': 'user', 'content': 'Retrieved passage. ' * 150}]
            return {'model': 'debug-bypass', 'choices': [{'message': {'content': 'Messages:\n' + globals()['json'].dumps(messages)}}]}
        if path.endswith('/tests/run'):
            sent.append(json)
        return await old_post(path, json=json, **kwargs)
    sent = []
    h.post = post
    h.cases.append({'id': 'case_1', 'assistant_id': 7, 'messages': [{'role': 'user', 'content': 'hello'}]})
    steps = [{'id': f'inspect_{i}', 'title': f'Inspect {i}', 'command': f'lamb assistant debug 7 --message "question {i}"'} for i in range(6)]
    steps.append({'id': 'saved', 'title': 'Debug run of the saved case', 'command': 'lamb test run 7 --case case_1 --debug'})
    await prepare(a, {'title': 'Inspect retrieval', 'steps': steps, 'assistant_calls': 0, 'tool_estimate': 8})
    if a.pending_action:
        await a._resolve_pending_action('yes')
    result = await a._execute_tool(tool('lamb plan execute'))
    assert result['success'], result
    answer = result['data']
    assert len(encode(answer)) <= RESULT_BYTES, 'the answer is returned whole, never as a cut preview'
    assert [s['status'] for s in answer['steps']] == ['completed'] * 7
    assert answer['steps'][0]['read'] == 'lamb assistant debug 7 --message "question 0"' or 'question 0' in answer['steps'][0]['read']
    assert answer['steps'][6]['runs'] == [{'id': 'run_1', 'case': 'case_1', 'read': 'lamb test run-detail run_1 --assistant 7'}]
    assert 'read' not in answer['steps'][6], 'a run is never repeated to read it'
    assert len(sent) == 1 and sent[0]['debug_bypass'] is True and sent[0]['scenario_id'] == 'case_1', 'the debug option reaches the test endpoint'
    assert 'lamb result read' in answer['next'] and 'not kept' in answer['next']
    assert a.auto_work.task['calls'] == 0, 'a debug run uses none of the assistant-call allowance'
    kept = a.auto_work.task['plan']['steps'][0]['result']
    assert kept['assembled_messages'][1]['content'].startswith('Retrieved passage'), 'the saved plan still holds the full result'


def test_debug_is_the_name_of_the_option_and_bypass_still_works():
    from lamb.aac.auto_work import call_count
    from lamb.aac.liteshell.shell import prepare_command
    for flag in ('--debug', '--bypass'):
        key, args, kwargs, _ = prepare_command(f'lamb test run 7 --case case_1 {flag}')
        assert key == 'test.run' and call_count(key, kwargs) == 0
    assert call_count(*prepare_command('lamb test run 7 --case case_1')[::2]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('run,words', [
    ('lamb test run 7 --case @create.case_id', 'referred to as @create.id'),
    ('lamb test run 7 --case Normal', "'Normal' is the title of the test that step create saves; run it with --case @create.id"),
    ('lamb test run 7 --case office-hours', "assistant 7 has no saved test 'office-hours'"),
])
async def test_a_plan_cannot_run_a_test_it_names_wrongly(run, words):
    """Seen on 29 November 2026 (#578): plans that ran the test they saved by a wrong field or by its title
    were approved, the step failed, and recovering took a second and a third approval."""
    a, h, _ = agent()
    payload = proposal()
    payload['steps'][1]['command'] = run
    result = await prepare(a, payload)
    assert not result.get('awaiting_user_confirmation') and not a.pending_action, result
    assert words in str(result.get('error')) and 'Step run' in str(result.get('error'))
    assert not h.cases and not h.runs   # nothing was saved or run


@pytest.mark.asyncio
async def test_a_plan_runs_an_existing_test_or_the_one_it_saves():
    a, h, _ = agent()
    h.cases.append({'id': 'case_existing', 'assistant_id': 7, 'title': 'Earlier'})
    assert (await prepare(a, proposal()))['awaiting_user_confirmation']        # @create.id
    a.pending_action = None
    existing = proposal(steps=[{'id': 'run', 'title': 'Run it', 'command': 'lamb test run 7 --case case_existing'}])
    assert (await prepare(a, existing))['awaiting_user_confirmation']


@pytest.mark.asyncio
async def test_a_plan_is_not_blocked_when_the_tests_cannot_be_read():
    a, h, _ = agent()
    async def unreadable(identifier):
        return None
    a.shell.test_case_ids = unreadable
    payload = proposal(steps=[{'id': 'run', 'title': 'Run it', 'command': 'lamb test run 7 --case anything'}])
    assert (await prepare(a, payload))['awaiting_user_confirmation']


@pytest.mark.asyncio
async def test_a_report_that_reviews_part_of_the_analysis_is_stopped_once():
    # JAP ANA-13, 2 December: a Full audit of 50 read one page (12 conversations) and saved prose about 50.
    a, http, _ = agent()
    receipt_id = '22222222-2222-4222-8222-222222222222'
    evidence = [{'label': f'Conversation {n}', 'chat_id': f'chat-{n}'} for n in range(1, 4)]
    old_get, old_post = http.get, http.post
    saved = []
    async def read(path, **kwargs):
        if '/analysis-reports/' in path:
            return {'id': receipt_id, 'evidence': evidence}
        return await old_get(path, **kwargs)
    async def write(path, json=None, **kwargs):
        if '/analysis-reports/' in path:
            saved.append(json)
            return {'id': receipt_id, 'assistant_id': 7, 'title': json['title'], 'content': json['content'], 'created_at': 1,
                    'destination': {'resource': 'assistant', 'id': '7', 'tab': 'analysis'}}
        return await old_post(path, json=json, **kwargs)
    http.get, http.post = read, write
    plan = await a.auto_work.prepare(proposal(steps=[{'id': 'read', 'title': 'Read', 'command': 'lamb assistant get 7'}],
        evaluate=False, report={'title': 'Analysis', 'assistant_id': '7', 'analysis_id': receipt_id}))
    plan['status'] = 'approved'
    a.auto_work.task['plan'] = plan
    await a.auto_work.execute_plan()
    partial = {'json': json.dumps({'content': '1 of 3 reviewed.', 'reviewed_labels': ['Conversation 1']})}
    with pytest.raises(ValueError, match='provided 3 conversations and the report declares 1 reviewed') as refusal:
        await a.auto_work.handle('report.save', [], partial)
    assert 'next_command' in str(refusal.value) and not saved
    report = await a.auto_work.handle('report.save', [], partial)
    assert report['destination']['tab'] == 'analysis' and saved[0]['reviewed_chat_ids'] == ['chat-1']


@pytest.mark.asyncio
@pytest.mark.parametrize('command, expected', [
    ('lamb test evaluate run_1 good --assistant 7', 'lamb test evaluate run_1 good --assistant 7'),
    ('lamb test evaluate run_1 mixed --assistant "prova carles"', 'lamb test evaluate run_1 mixed --assistant 7'),
    ('lamb test evaluate run_1 good "prova carles"', 'lamb test evaluate run_1 good 7'),
    ('lamb test evaluate run_1 "prova carles" bad', 'lamb test evaluate run_1 7 bad'),
])
async def test_a_verdict_is_never_resolved_as_an_assistant(command, expected):
    """JAP round 4, DEMO run o: 'test evaluate RUN good --assistant 156' was refused before approval
    with "No accessible assistant matches 'good'"; the open plan could then be neither finished nor replaced."""
    a, _, _ = agent()
    normalized = await a.auto_work.normalize(command)
    assert shlex.split(normalized) == shlex.split(expected)


@pytest.mark.asyncio
@pytest.mark.parametrize('extra', [
    {'reviewed_chat_ids': [1, 2, 3]},
    {'reviewed_chat_ids': None},
    {'reviewed_labels': ['Conversation 9']},
    {'reviewed_chat_ids': 'run_1', 'reviewed_labels': ['untrusted']},
])
async def test_qa_reports_use_executed_runs_even_with_model_supplied_conversation_fields(extra):
    """JAP DEMO-07/08. A QA plan has no activity-analysis draft or conversation receipt."""
    a, h, checkpoints = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    executed = await a._execute_tool(tool('lamb plan execute'))
    assert (await a._execute_tool(tool('lamb test evaluate run_1 7 mixed --notes Focus')))['success']
    command = 'lamb report save --json ' + shlex.quote(json.dumps({'content': 'One real result', **extra}))
    saved = await a._execute_tool(tool(command))
    assert saved['success'] and not a.pending_action, saved
    assert 'report save --content' in executed['data']['next']
    assert saved['data']['run_ids'] == ['run_1']
    assert 'ignored' in saved['data']['notice'].lower()
    assert saved['data']['destination']['tab'] == 'tests'
    assert (await a._execute_tool(tool('lamb plan finish')))['success']
    assert not (await a._execute_tool(tool(command)))['success']
    assert len(h.runs) == 1 and len(h.evaluations) == 1
    second, _, _ = agent()
    second.skill_state = checkpoints[-1]
    second.auto_work = AutoWork(second)
    report = await second.auto_work.handle('report.get', [saved['data']['id']], {})
    assert report['content'] == 'One real result' and report['run_ids'] == ['run_1']
    assert not any(key in report for key in extra)
    assert 'untrusted' not in json.dumps(report)


@pytest.mark.asyncio
async def test_no_report_instructions_or_new_report_when_none_was_approved():
    a, _, _ = agent()
    await prepare(a, proposal(report=None, evaluate=False))
    await a._resolve_pending_action('yes')
    executed = await a._execute_tool(tool('lamb plan execute'))
    assert 'report' not in executed['data']['next']
    assert not (await a._execute_tool(tool('lamb report save --content Unrequested')))['success']
    assert not a.auto_work.state['reports']
    assert (await a._execute_tool(tool('lamb plan finish')))['success']


@pytest.mark.asyncio
async def test_after_reloaded_qa_results_a_separate_approval_can_improve_and_rerun():
    a, h, saved = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    await a._execute_tool(tool('lamb plan execute'))
    await a._execute_tool(tool('lamb test evaluate run_1 7 mixed --notes Focus'))
    result = await a._execute_tool(tool('lamb report save --content Baseline --reviewed 123'))
    assert result['success'] and result['data']['run_ids'] == ['run_1']
    assert (await a._execute_tool(tool('lamb plan finish')))['success']
    later, _, checkpoints = agent()
    later.skill_state = copy.deepcopy(saved[-1])
    later.shell._http_client = h
    later.auto_work = AutoWork(later)
    later.shell.knowledge['auto_work'] = later.auto_work
    correction = proposal(title='Improve focus and repeat the same case', steps=[
        {'id': 'edit', 'command': 'lamb assistant update 7 --system-prompt Focus'},
        {'id': 'repeat', 'command': 'lamb test run 7 --case case_1', 'after': 'edit'}])
    pending = await prepare(later, correction)
    assert pending.get('awaiting_user_confirmation'), pending
    assert h.assistant['system_prompt'] == 'Original' and h.calls == 1
    await later._resolve_pending_action('yes')
    assert (await later._execute_tool(tool('lamb plan execute')))['success']
    assert h.assistant['system_prompt'] == 'Focus'
    assert [r['scenario_id'] for r in h.runs] == ['case_1', 'case_1']
    await later._execute_tool(tool('lamb test evaluate run_2 7 good --notes Focus'))
    assert (await later._execute_tool(tool('lamb report save --content Comparison')))['success']
    assert (await later._execute_tool(tool('lamb plan finish')))['success']
    assert [r['run_ids'] for r in checkpoints[-1]['execution']['reports']] == [['run_1'], ['run_2']]
    assert h.calls == 2 and len(h.cases) == 1 and len(h.evaluations) == 2


def extension(*commands, **fields):
    return {'title': 'Evaluate the answers',
            'steps': [{'id': f'judge_{i}', 'title': 'Assess this run', 'command': command}
                      for i, command in enumerate(commands)], **fields}


@pytest.mark.asyncio
@pytest.mark.parametrize('evaluation', [
    'lamb test evaluate run_1 7 good --notes Good',
    'lamb test evaluate run_1 mixed 7 --notes Missing',
    'lamb test evaluate run_1 bad --assistant 7 --notes Wrong',
])
async def test_redirect_an_extension_that_only_repeats_an_approved_evaluation(evaluation):
    a, h, _ = agent()
    await prepare(a, proposal())
    await a._resolve_pending_action('yes')
    assert (await a._execute_tool(tool('lamb plan execute')))['success']
    before = copy.deepcopy(a.auto_work.task['plan'])
    more = extension(evaluation)
    result = await a._execute_tool(tool('lamb plan extend --json ' + shlex.quote(json.dumps(more))))
    assert not result.get('success') and 'lamb test evaluate' in result.get('error', '')
    assert not a.pending_action and not h.evaluations and a.auto_work.task['plan'] == before
    assert (await a._execute_tool(tool(evaluation)))['success']
    assert len(h.evaluations) == 1 and not a.pending_action and h.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('cmds,fields,evaluate', [
    (['lamb test evaluate run_1 7 good'], {}, False),
    (['lamb test evaluate run_1 8 good'], {}, True),
    (['lamb test evaluate earlier 7 good'], {}, True),
    (['lamb test evaluate run_1 7 good', 'lamb test add 7 Another --message hello'], {}, True),
    (['lamb test evaluate run_1 7 good'], {'report': {'title': 'Another report', 'assistant_id': '7'}}, True),
    (['lamb test evaluate run_1 7 good'], {'assistant_calls': 20}, True),
])
async def test_extension_that_requests_any_new_work_still_requires_approval(cmds, fields, evaluate):
    a, h, _ = agent()
    await prepare(a, proposal(evaluate=evaluate))
    await a._resolve_pending_action('yes')
    assert (await a._execute_tool(tool('lamb plan execute')))['success']
    more = extension(*cmds, **fields)
    result = await a._execute_tool(tool('lamb plan extend --json ' + shlex.quote(json.dumps(more))))
    assert result.get('awaiting_user_confirmation') and a.pending_action, result
    assert not h.evaluations and len(h.cases) == h.calls == 1
