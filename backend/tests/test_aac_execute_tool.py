"""Characterization of AgentLoop._execute_tool before it is split up (#600).

These tests pin what the current code does on the branches the rest of the suite does not reach, and the
order of its checks, so that moving the code into smaller modules cannot change behaviour unnoticed.
No network, database or provider: the shell is a recording fake and Auto work is either the real
controller (with the fixture of test_aac_auto_work) or a small fake whose answers each test chooses.
"""
import uuid
from types import SimpleNamespace as N
from unittest.mock import AsyncMock

import pytest

from lamb.aac.agent.loop import AgentLoop
from lamb.aac.authorization import ActionAuthorizer
from lamb.aac.liteshell.shell import ShellResult
from tests.test_aac_auto_work import agent as auto_agent
from tests.test_aac_legacy import tool

APPROVAL_MESSAGE = (
    "This action needs user approval. Briefly describe what will change (1-2 lines). "
    "Then ask for confirmation IN THE USER'S LANGUAGE using a yes/no format. "
    "Do NOT use numbered options. Examples by language:\n"
    "  English: **Approve? (y)es / (n)o / tell me more**\n"
    "  Spanish: **Confirmar? (s)i / (n)o / cuéntame más**\n"
    "  Catalan: **Confirmar? (s)í / (n)o / explica'm més**\n"
    "  Basque: **Onartu? (b)ai / (e)z / gehiago kontatu**\n"
    "Use the language you have been speaking in this conversation."
)


class FakeAutoWork:
    """The part of the AutoWork controller _execute_tool talks to, with answers fixed by the test."""

    def __init__(self, *, calls=0, call_limit=10, covered=False, anticipated=0, batch=None, plan=None, journal=()):
        self.task = {'calls': calls, 'call_limit': call_limit}
        self.state = {'journal': list(journal)}
        self.rejections = 0
        self.executing = None
        self._covered, self._anticipated, self._batch, self._plan = covered, anticipated, batch, plan
        self.prepared, self.costed, self.executed, self.saves = [], [], [], 0

    async def normalize(self, command):
        return command

    async def prepare(self, proposed, *, extend=False):
        self.prepared.append((proposed, extend))
        return self._plan

    def approve(self, plan):
        raise AssertionError('a plan that needs approval is never approved here')

    def covered(self, command):
        return self._covered

    async def cost(self, command):
        self.costed.append(command)
        return self._anticipated, self._batch

    def save(self):
        self.saves += 1

    async def execute(self, command, *, confirmed=False, review=None):
        self.executed.append((command, confirmed, review))
        return ShellResult(True, data={'executed': command}, command=command)


def loop(**kwargs):
    shell = N(execute=AsyncMock(return_value=ShellResult(True, data={'ok': True})), history=[])
    return AgentLoop(shell=shell, llm_client=None, model='fake', **kwargs), shell


def without_nonce(pending):
    pending = dict(pending)
    uuid.UUID(pending.pop('nonce'))  # a fresh UUID4 string
    return pending


def audit_without_ts(a):
    return [{k: v for k, v in event.items() if k != 'ts'} for event in a.tool_audit]


def queued_reply(command, action_key, interpretations=()):
    return {'success': True, 'awaiting_user_confirmation': True, 'action': action_key, 'command': command,
            'machine_translation_interpretations': list(interpretations), 'message': APPROVAL_MESSAGE}


# --- plan.prepare / plan.extend with --json that is not JSON (lines 830-832) ---------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['prepare', 'extend'])
async def test_plan_json_that_is_not_json_is_refused_and_counted_as_a_rejection(operation):
    a, http, saved = auto_agent()
    result = await a._execute_tool(tool(f'lamb plan {operation} --json not-json'))
    assert result == {'success': False, 'error': (
        'The plan after --json is not valid JSON, so it was not read. Nothing was executed. Call the '
        'prepare_plan tool, which takes the title and each step as fields.')}
    assert a.auto_work.rejections == 1
    assert a.pending_action is None and a.tool_audit == [] and saved == []
    assert http.calls == 0 and http.cases == []


# --- plan.allow-calls (lines 839-843) ----------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize('ceiling', ['0', '201'])
async def test_allow_calls_outside_one_to_two_hundred_is_refused(ceiling):
    a, shell = loop()
    a.auto_work = FakeAutoWork(call_limit=10)
    result = await a._execute_tool(tool(f'lamb plan allow-calls {ceiling}'))
    assert result == {'success': False, 'error': 'Call allowance must be 1..200'}
    assert a.pending_action is None and a.tool_audit == [] and a.auto_work.costed == []


@pytest.mark.asyncio
async def test_allow_calls_that_is_not_a_number_returns_the_int_conversion_error():
    a, shell = loop()
    a.auto_work = FakeAutoWork(call_limit=10)
    result = await a._execute_tool(tool('lamb plan allow-calls many'))
    assert result == {'success': False, 'error': "invalid literal for int() with base 10: 'many'"}
    assert a.pending_action is None


@pytest.mark.asyncio
@pytest.mark.parametrize('ceiling', ['1', '10'])
async def test_allow_calls_not_above_the_current_limit_runs_without_approval(ceiling):
    a, shell = loop()
    a.auto_work = FakeAutoWork(call_limit=10)
    command = f'lamb plan allow-calls {ceiling}'
    result = await a._execute_tool(tool(command))
    assert result == {'success': True, 'data': {'executed': command}}
    assert a.auto_work.executed == [(command, False, None)]
    assert a.pending_action is None
    shell.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_allow_calls_above_the_current_limit_is_queued_for_approval():
    a, shell = loop()
    a.auto_work = FakeAutoWork(call_limit=10)
    command = 'lamb plan allow-calls 11'
    result = await a._execute_tool(tool(command))
    assert result == queued_reply(command, 'plan.allow-calls')
    assert without_nonce(a.pending_action) == {'command': command, 'action_key': 'plan.allow-calls',
                                               'machine_translation_interpretations': [], 'tool_call_id': 'call-1'}
    assert a.auto_work.executed == [] and a.auto_work.saves == 1


# --- the technical limit of 200 calls (line 851) -----------------------------------------------------

@pytest.mark.asyncio
async def test_a_command_that_would_pass_two_hundred_calls_is_refused():
    a, shell = loop()
    a.auto_work = FakeAutoWork(calls=150, call_limit=200, anticipated=51)
    result = await a._execute_tool(tool('lamb assistant chat 7 --message hi'))
    assert result == {'success': False,
                      'error': 'The task exceeds its technical limit of 200 assistant calls. Completed work is saved.'}
    assert a.pending_action is None and a.tool_audit == [] and a.auto_work.executed == []
    shell.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_exactly_two_hundred_calls_is_not_refused_but_asks_with_the_new_limit():
    a, shell = loop()
    a.auto_work = FakeAutoWork(calls=199, call_limit=10, anticipated=1, batch=[{'id': 'case_1'}])
    command = 'lamb assistant chat 7 --message hi'
    result = await a._execute_tool(tool(command))
    assert result == queued_reply(command, 'assistant.chat')
    assert without_nonce(a.pending_action) == {
        'command': command, 'action_key': 'assistant.chat', 'machine_translation_interpretations': [],
        'tool_call_id': 'call-1', 'call_limit': 200, 'batch_snapshot': [{'id': 'case_1'}]}


# --- machine-translation interpretations (line 862) --------------------------------------------------

INTERPRETATIONS = [{'source': 'repàs', 'meaning': 'review session'}]


def interpreted_loop(**kwargs):
    a, shell = loop(skill_state={'translation_interpretations': [dict(i) for i in INTERPRETATIONS]}, **kwargs)
    a.required_skill = lambda *args: None
    return a, shell


@pytest.mark.asyncio
async def test_an_otherwise_automatic_write_is_queued_while_interpretations_are_unreviewed():
    a, shell = interpreted_loop()
    command = 'lamb assistant chat 7 --message hola'
    result = await a._execute_tool(tool(command))
    assert result == queued_reply(command, 'assistant.chat', INTERPRETATIONS)
    assert without_nonce(a.pending_action) == {'command': command, 'action_key': 'assistant.chat',
                                               'machine_translation_interpretations': INTERPRETATIONS,
                                               'tool_call_id': 'call-1'}
    # The pending action holds copies, not the session's own dictionaries.
    assert a.pending_action['machine_translation_interpretations'][0] is not a.skill_state['translation_interpretations'][0]
    shell.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_interpretations_do_not_hold_back_reads():
    a, shell = interpreted_loop()
    result = await a._execute_tool(tool('lamb assistant list'))
    assert result == {'success': True, 'data': {'ok': True}}
    assert a.pending_action is None
    shell.execute.assert_awaited_once_with('lamb assistant list')


@pytest.mark.asyncio
async def test_interpretations_do_not_hold_back_an_auto_work_command_that_is_not_a_mutation():
    a, shell = interpreted_loop()
    a.auto_work = FakeAutoWork(call_limit=10)
    command = 'lamb assistant chat 7 --message hola'
    result = await a._execute_tool(tool(command))
    assert result == {'success': True, 'data': {'executed': command}}
    assert a.pending_action is None and a.auto_work.executed == [(command, False, None)]


# --- skill.load context (lines 871, 873) -------------------------------------------------------------

def skill_loop():
    a, shell = loop(skill_state={'context': {'audience': 'teachers'}, 'skill_id': None})
    activated = []

    def activate(skill_id, context):
        activated.append((skill_id, context))
        a.skill_state['skill_id'] = skill_id
        return f'Recipe for {skill_id}'
    a.activate_skill = activate
    return a, shell, activated


@pytest.mark.asyncio
@pytest.mark.parametrize('option', ['--assistant', '-a'])
async def test_skill_load_passes_assistant_and_language_into_the_context(option):
    a, shell, activated = skill_loop()
    command = f'lamb skill load rubric-design {option} 12 --language ca'
    result = await a._execute_tool(tool(command))
    assert result == {'success': True, 'data': 'Recipe for rubric-design', 'action_executed': False,
                      'skill_loaded': 'rubric-design'}
    assert activated == [('rubric-design', {'audience': 'teachers', 'assistant_id': '12', 'language': 'ca'})]
    assert a.skill_state['context'] == {'audience': 'teachers'}  # the session context itself is not changed
    assert audit_without_ts(a) == [{'command': command, 'action_key': 'skill.load', 'intent': 'Switching to skill',
                                    'success': True, 'phase': 'completed', 'elapsed_ms': 0,
                                    'artifacts': [{'type': 'skill', 'id': 'rubric-design', 'action': 'read'}],
                                    'summary': 'keys: skill_id'}]
    shell.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_skill_load_runs_before_the_never_policy_is_looked_at():
    a, shell, activated = skill_loop()
    a.authorizer = ActionAuthorizer({'skill.load': 'never'})
    result = await a._execute_tool(tool('lamb skill load rubric-design'))
    assert result['success'] is True and result['skill_loaded'] == 'rubric-design'
    assert activated == [('rubric-design', {'audience': 'teachers'})]


# --- session.rename gets the session (line 888) ------------------------------------------------------

@pytest.mark.asyncio
async def test_session_rename_gets_the_current_session_appended():
    a, shell = loop(session_id='sess-42')
    result = await a._execute_tool(tool('lamb session rename "Rubric work"'))
    assert result == {'success': True, 'data': {'ok': True}}
    shell.execute.assert_awaited_once_with('lamb session rename "Rubric work" --session sess-42')
    assert a.tool_audit[-1]['command'] == 'lamb session rename "Rubric work" --session sess-42'


@pytest.mark.asyncio
@pytest.mark.parametrize('session_id, command', [
    ('sess-42', 'lamb session rename "Rubric work" --session other'),
    ('', 'lamb session rename "Rubric work"'),
    # The check is on the text: a title that mentions --session also stops the injection.
    ('sess-42', 'lamb session rename "about --session flags"'),
])
async def test_session_rename_is_left_alone_when_it_names_a_session_or_there_is_none(session_id, command):
    a, shell = loop(session_id=session_id)
    await a._execute_tool(tool(command))
    shell.execute.assert_awaited_once_with(command)


# --- one approval at a time (line 894) ---------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_second_write_is_refused_while_one_awaits_confirmation():
    earlier = {'nonce': 'n-1', 'command': 'lamb assistant delete 3', 'action_key': 'assistant.delete',
               'machine_translation_interpretations': [], 'tool_call_id': 'call-0'}
    a, shell = loop(pending_action=dict(earlier))
    result = await a._execute_tool(tool('lamb assistant delete 4'))
    assert result == {'success': False, 'awaiting_user_confirmation': True,
                      'error': 'An action is already awaiting confirmation'}
    assert a.pending_action == earlier and a.tool_audit == []
    shell.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_read_still_runs_while_a_write_awaits_confirmation():
    a, shell = loop(pending_action={'command': 'lamb assistant delete 3', 'action_key': 'assistant.delete'})
    result = await a._execute_tool(tool('lamb assistant list'))
    assert result == {'success': True, 'data': {'ok': True}}
    assert a.pending_action == {'command': 'lamb assistant delete 3', 'action_key': 'assistant.delete'}


# --- Moodle imports are reviewed before they are queued (lines 913-917) ------------------------------

IMPORT = 'moodle import refresh imp_9'


@pytest.mark.asyncio
async def test_a_moodle_import_is_queued_with_its_review():
    a, shell = loop()
    reviewed = []
    shell.moodle = N(prepare_import=lambda key, params: reviewed.append((key, dict(params))) or
                     {'review_id': 'r1', 'files': ['a.pdf']})
    result = await a._execute_tool(tool(IMPORT))
    assert result == queued_reply(IMPORT, 'moodle.import.refresh')
    assert reviewed == [('import.refresh', {'import_id': 'imp_9'})]
    assert without_nonce(a.pending_action) == {
        'command': IMPORT, 'action_key': 'moodle.import.refresh', 'machine_translation_interpretations': [],
        'tool_call_id': 'call-1', 'moodle_review': {'review_id': 'r1', 'files': ['a.pdf']}}
    shell.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_moodle_import_whose_review_fails_is_not_queued():
    a, shell = loop()

    def fail(key, params):
        raise RuntimeError('The source is no longer in the course')
    shell.moodle = N(prepare_import=fail)
    result = await a._execute_tool(tool(IMPORT))
    assert result == {'success': False, 'error': 'The source is no longer in the course'}
    assert a.pending_action is None and a.tool_audit == []
    shell.execute.assert_not_awaited()


# --- a prepared plan names the assistants of its test steps (lines 934-935) --------------------------

@pytest.mark.asyncio
async def test_plan_steps_that_cannot_be_parsed_are_skipped_when_naming_subjects():
    plan = {'id': 'plan_1', 'needs_approval': True, 'steps': [
        {'id': 'broken', 'command': 'lamb test run "unclosed'},
        {'id': 'unknown', 'command': 'lamb frobnicate now'},
        {'id': 'read', 'command': 'lamb assistant get 7'},
        {'id': 'run', 'command': 'lamb test run 7 --case c1'},
        {'id': 'again', 'command': 'lamb test run 7 --case c2'}]}
    a, shell = loop()
    a.auto_work = FakeAutoWork(plan=plan)
    shell.assistant_name = AsyncMock(return_value='133_stats_tutor')
    command = "lamb plan prepare --json '{\"title\": \"T\"}'"
    result = await a._execute_tool(tool(command))
    assert result == queued_reply(command, 'plan.prepare')
    assert a.auto_work.prepared == [({'title': 'T'}, False)]
    assert without_nonce(a.pending_action) == {
        'command': command, 'action_key': 'plan.prepare', 'machine_translation_interpretations': [],
        'tool_call_id': 'call-1', 'plan': plan, 'subjects': {'7': 'stats_tutor'}}
    shell.assistant_name.assert_awaited_once_with('7')
    assert a.auto_work.saves == 1


# --- change.restore shows what it restores (lines 956-958) -------------------------------------------

JOURNAL = [{'id': 'chg_1', 'key': 'assistant.update', 'before': {'system_prompt': 'Old'},
            'after': {'system_prompt': 'New'}, 'restorable': True}]


@pytest.mark.asyncio
async def test_change_restore_carries_the_before_and_after_of_its_journal_entry():
    a, shell = loop()
    a.auto_work = FakeAutoWork(journal=JOURNAL)
    result = await a._execute_tool(tool('lamb change restore chg_1'))
    assert result == queued_reply('lamb change restore chg_1', 'change.restore')
    assert without_nonce(a.pending_action) == {
        'command': 'lamb change restore chg_1', 'action_key': 'change.restore',
        'machine_translation_interpretations': [], 'tool_call_id': 'call-1',
        'change_review': {'before': {'system_prompt': 'Old'}, 'after': {'system_prompt': 'New'}}}


@pytest.mark.asyncio
async def test_change_restore_of_an_unknown_entry_has_no_review():
    a, shell = loop()
    a.auto_work = FakeAutoWork(journal=JOURNAL)
    await a._execute_tool(tool('lamb change restore chg_2'))
    assert 'change_review' not in a.pending_action


# --- a shell exception becomes a failed result (line 996) --------------------------------------------

@pytest.mark.asyncio
async def test_an_exception_from_the_shell_is_returned_as_a_failure_and_audited():
    a, shell = loop()
    shell.execute = AsyncMock(side_effect=RuntimeError('connection reset'))
    result = await a._execute_tool(tool('lamb assistant get 7'))
    assert result == {'success': False, 'error': 'connection reset'}
    assert audit_without_ts(a) == [{'command': 'lamb assistant get 7', 'action_key': 'assistant.get',
                                    'intent': 'Reading assistant config', 'success': False, 'phase': 'failed',
                                    'elapsed_ms': 0, 'artifacts': [{'type': 'assistant', 'id': '7', 'action': 'read'}],
                                    'summary': 'error: connection reset'}]


# --- order of checks ---------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_never_wins_over_a_plan_grant_and_over_the_call_allowance():
    for auto_work in [FakeAutoWork(covered=True), FakeAutoWork(calls=10, call_limit=10, anticipated=1)]:
        a, shell = loop(authorizer=ActionAuthorizer({'test.run': 'never'}))
        a.auto_work = auto_work
        result = await a._execute_tool(tool('lamb test run 7 --case c1'))
        assert result == {'success': False, 'error': "Action 'test.run' is not allowed"}
        assert a.pending_action is None and auto_work.executed == [] and a.tool_audit == []


@pytest.mark.asyncio
async def test_the_technical_call_limit_is_checked_before_never():
    a, shell = loop(authorizer=ActionAuthorizer({'test.run': 'never'}))
    a.auto_work = FakeAutoWork(calls=200, call_limit=200, anticipated=1)
    result = await a._execute_tool(tool('lamb test run 7 --case c1'))
    assert result == {'success': False,
                      'error': 'The task exceeds its technical limit of 200 assistant calls. Completed work is saved.'}


@pytest.mark.asyncio
async def test_a_plan_grant_runs_a_write_without_approval_and_confirmed():
    a, shell = loop()
    a.auto_work = FakeAutoWork(covered=True)
    result = await a._execute_tool(tool('lamb test run 7 --case c1'))
    assert result == {'success': True, 'data': {'executed': 'lamb test run 7 --case c1'}}
    assert a.auto_work.executed == [('lamb test run 7 --case c1', True, None)]


@pytest.mark.asyncio
async def test_help_is_never_queued_and_skips_auto_work_and_interpretations():
    for setup in ['plain', 'auto_work', 'interpretations', 'pending']:
        a, shell = interpreted_loop() if setup == 'interpretations' else loop()
        if setup == 'auto_work':
            a.auto_work = FakeAutoWork()
        if setup == 'pending':
            a.pending_action = {'command': 'lamb assistant delete 3', 'action_key': 'assistant.delete'}
        command = 'lamb assistant delete 5 --help'
        result = await a._execute_tool(tool(command))
        if setup == 'auto_work':
            assert result == {'success': True, 'data': {'executed': command}}
            assert a.auto_work.costed == [] and a.auto_work.executed == [(command, False, None)]
        else:
            assert result == {'success': True, 'data': {'ok': True}}
            shell.execute.assert_awaited_once_with(command)
        assert a.pending_action in (None, {'command': 'lamb assistant delete 3', 'action_key': 'assistant.delete'})


@pytest.mark.asyncio
async def test_a_command_outside_the_offered_set_is_refused_before_any_policy():
    a, shell = loop(authorizer=ActionAuthorizer({'assistant.delete': 'never'}),
                    pending_action={'command': 'lamb assistant delete 3', 'action_key': 'assistant.delete'})
    shell.allowed_commands = {'assistant.list'}
    a.auto_work = FakeAutoWork(covered=True)
    result = await a._execute_tool(tool('lamb assistant delete 5'))
    assert result == {'success': False, 'error': 'This command is outside your role; ask the appropriate administrator'}
    result = await a._execute_tool(tool('moodle import refresh imp_9'))
    assert result == {'success': False, 'error': (
        'Moodle is not connected for this account, or the organization has not enabled it. '
        'The command was not executed. The user connects Moodle on the Moodle page.')}
    assert a.auto_work.costed == [] and a.auto_work.executed == [] and a.tool_audit == []
    shell.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_unparsable_command_returns_the_explained_error_and_is_audited():
    a, shell = loop()
    command = 'lamb assistant list "unclosed'
    result = await a._execute_tool(tool(command))
    error = ('The command text has an unbalanced quotation mark, so it could not be read. Nothing was executed. '
             'Send the same command again with every quoted value closed; keep the text as you intended it.')
    assert result == {'success': False, 'error': error}
    assert audit_without_ts(a) == [{'command': command, 'action_key': '', 'intent': command[:50], 'success': False,
                                    'phase': 'failed', 'elapsed_ms': 0,
                                    'artifacts': [{'type': 'assistant', 'id': '"unclosed', 'action': 'read'}],
                                    'summary': 'error: ' + error[:80]}]
    assert a.pending_action is None
    shell.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_unbalanced_plan_counts_as_a_rejection_but_an_unknown_command_does_not():
    a, shell = loop()
    a.auto_work = FakeAutoWork()
    await a._execute_tool(tool("lamb plan prepare --json '{\"title\": \"T\"}"))
    assert a.auto_work.rejections == 1
    result = await a._execute_tool(tool('lamb frobnicate now'))
    assert result == {'success': False, 'error': (
        "Unknown command 'frobnicate now': this command does not exist and was not executed. "
        "Use 'lamb help' to list supported commands.")}
    assert a.auto_work.rejections == 1 and len(a.tool_audit) == 2


@pytest.mark.asyncio
async def test_a_plain_write_is_queued_with_exactly_these_fields():
    a, shell = loop()
    command = 'lamb assistant delete 5'
    result = await a._execute_tool(tool(command, ident='call-77'))
    assert result == {
        'success': True,
        'awaiting_user_confirmation': True,
        'action': 'assistant.delete',
        'command': command,
        'machine_translation_interpretations': [],
        'message': APPROVAL_MESSAGE,
    }
    assert list(a.pending_action) == ['nonce', 'command', 'action_key', 'machine_translation_interpretations', 'tool_call_id']
    assert without_nonce(a.pending_action) == {'command': command, 'action_key': 'assistant.delete',
                                               'machine_translation_interpretations': [], 'tool_call_id': 'call-77'}
    assert audit_without_ts(a) == [{'command': command, 'action_key': 'assistant.delete',
                                    'intent': 'Deleting assistant [awaiting confirmation]', 'success': True,
                                    'phase': 'awaiting_confirmation', 'elapsed_ms': 0,
                                    'artifacts': [{'type': 'assistant', 'id': '5', 'action': 'delete'}],
                                    'summary': ''}]
    shell.execute.assert_not_awaited()
