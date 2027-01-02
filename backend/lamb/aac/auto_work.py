"""Bounded task execution. A plan grants exact mutations, never a policy bypass.

The session turn lock serializes execution; checkpoints precede dispatch. An
interrupted mutation stays uncertain and is never blindly replayed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shlex
import time
import uuid

from lamb.aac.authorization import ActionAuthorizer
from lamb.aac.plan_fields import STEP_ID, dependency_problem, report_problem
from lamb.aac.liteshell.shell import COMMAND_CONTRACTS, prepare_command, report_json_problem, ShellResult

LIMIT = 10
MAX_STEPS = 50
MAX_TOOLS = 250
MAX_CALLS = 200
PLAN_ATTEMPTS = 3  # rejected proposals in one turn before LEGATUS must stop and tell the user (#568)
REF = re.compile(r'^@([a-z][a-z0-9_]{0,39})((?:\.[a-zA-Z0-9_]+)+)$')
MUTATIONS = {'test.add', 'test.run', 'test.evaluate', 'report.save', 'change.restore'}
CONTROL = {'plan.prepare', 'plan.extend', 'plan.execute', 'plan.status', 'plan.finish', 'plan.cancel', 'plan.reconcile', 'plan.allow-calls', 'change.list', 'change.get', 'report.get'}


def stamp():
    return time.time()


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def canonical(command):
    key, args, kwargs, help_requested = prepare_command(command)
    return [key, args, kwargs, help_requested]


def mutation(key, kwargs=None):
    if key in CONTROL or key.startswith(('notebook.', 'session.')):
        return False
    if key == 'assistant.chat':
        return (kwargs or {}).get('persist') in (True, 'true')
    return key in MUTATIONS or ActionAuthorizer().check(key) == 'ask'


REPORT_STEP = ("report.save cannot be a plan step. Remove this step and keep or add the plan's report field "
               '(title and assistant_id, plus analysis_id for an activity analysis). After the approved plan has run '
               'with lamb plan execute, save the report as its own command, lamb report save --json '
               '\'{"content": "..."}\' (an activity analysis adds "reviewed_labels"), then run lamb plan finish. '
               'A plan needs at least one step: if this was its only step, put the access check '
               'lamb assistant get ASSISTANT_ID in its place.')


def plan_step_refusal(key, help_requested=False):
    """Why a command cannot be a plan step, or None when it can. The structured renderer asks this before it
    checks any option, so the model learns the rule on its first proposal (ANA-07, 2 December 2026)."""
    if not (key.startswith(('plan.', 'report.', 'change.', 'skill.')) or help_requested or ActionAuthorizer().check(key) == 'never'):
        return None
    return REPORT_STEP if key == 'report.save' else f'{key} cannot be a plan step'


def substitute(command, steps, *, preview=False, recovering=None):
    """Replace @step.field tokens by the identifiers earlier steps returned. `recovering` names a step that
    completed only in part and that this command is allowed to read, because it exists to recover from it."""
    tokens = shlex.split(command)
    for index, token in enumerate(tokens):
        match = REF.fullmatch(token)
        if not match:
            continue
        name, path = match.groups()
        source = next((s for s in steps if s['id'] == name), None)
        if source is None:
            raise ValueError(f'Unknown earlier step reference: {token}')
        if preview:
            tokens[index] = '1'
            continue
        if source.get('partial') and name != recovering:
            raise ValueError(f'Referenced step {name} completed only in part; its result is not built on until it is whole')
        if source.get('status') != 'completed' and not (source.get('partial') and name == recovering):
            raise ValueError(f'Referenced step {name} has not completed')
        value = source.get('result')
        if path == '.id' and isinstance(value, dict) and 'id' not in value:
            # A new Knowledge Base or assistant comes back as kb_id or assistant_id. The model may ask for its id.
            path = next((f'.{field}' for field in ('kb_id', 'assistant_id') if field in value), path)
        for field in path[1:].split('.'):
            try:
                value = value[int(field)] if isinstance(value, list) else value[field]
            except (IndexError, KeyError, TypeError, ValueError):
                raise ValueError(f'Result has no reference {token}') from None
        # References are identifiers, not arbitrary source text or commands.
        if not isinstance(value, (str, int)) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', str(value)):
            raise ValueError(f'Reference {token} is not a resource identifier')
        tokens[index] = str(value)
    return shlex.join(tokens)


def task_state(state):
    execution = state.setdefault('execution', {})
    execution.setdefault('mode', 'guided')
    execution.setdefault('journal', [])
    execution.setdefault('reports', [])
    execution.setdefault('task', {'id': str(uuid.uuid4()), 'calls': 0, 'call_limit': LIMIT,
                                  'tools': 0, 'status': 'active', 'created_at': stamp()})
    return execution


class AutoWork:
    def __init__(self, agent):
        self.agent = agent
        self.state = task_state(agent.skill_state)
        self.executing = None
        self.current_entry = None
        self.rejections = 0  # proposals refused in this turn; a controller lives for one turn

    @property
    def task(self):
        return self.state['task']

    @property
    def enabled(self):
        return self.state['mode'] == 'auto'

    def save(self):
        callback = getattr(self.agent, 'checkpoint', None)
        if callback:
            callback()

    def public(self):
        plan = self.task.get('plan')
        return {'mode': self.state['mode'], 'task_id': self.task['id'], 'calls': self.task['calls'],
                'call_limit': self.task['call_limit'], 'tools': self.task['tools'],
                'status': self.task['status'],
                'result': self.task.get('result'),
                'plan': {k: plan[k] for k in ('id', 'title', 'status') if k in plan} if plan else None,
                'steps': [{k: s[k] for k in ('id', 'title', 'status', 'error') if k in s}
                          for s in plan.get('steps', [])] if plan else [],
                'reports': [{k: r[k] for k in ('id', 'title', 'task_id', 'destination', 'created_at') if k in r} for r in self.state['reports']],
                'changes': len(self.state['journal'])}

    async def progress(self):
        bridge = getattr(getattr(self.agent.shell, 'frontend', None), '__self__', None)
        emit = getattr(bridge, 'emit', None)
        if emit:
            await emit({'status': 'execution', 'execution': self.public()})

    async def normalize(self, command):
        key, args, kwargs, help_requested = prepare_command(command)
        if help_requested:
            return command
        from lamb.aac.resource_names import resolve
        if key == 'change.restore':
            entries = await self.agent.shell._get_http().get(f'/creator/aac/sessions/{self.agent.session_id}/changes')
            if not any(e['id'] == args[0] and e.get('restorable') for e in entries):
                raise ValueError('No currently accessible restorable change has that ID')
        index, kind = None, None
        if key.startswith(('assistant.', 'test.', 'analytics.')) and args and key not in {'assistant.create'}:
            kind, index = 'assistant', 0
            if key in {'test.evaluate', 'test.run-detail', 'test.case-detail', 'test.scenario-detail', 'test.delete-case', 'test.delete-scenario'}:
                index = 1 if len(args) > 1 else None
            if key == 'test.evaluate' and len(args) > 1 and args[1] in {'good', 'bad', 'mixed'}:
                # RUN VERDICT ASSISTANT, or RUN VERDICT --assistant ID: the verdict is never a name.
                index = 2 if len(args) > 2 else None
        elif key.startswith(('kb.', 'library.')) and args and key not in {'kb.create', 'library.create'}:
            kind, index = key.split('.')[0], 0
            if key == 'kb.add' and not REF.fullmatch(str(args[1])):
                args[1] = await resolve(self.agent.shell._get_http(), 'library', args[1])
                command = render(key, args, kwargs)
        if index is not None and not str(args[index]).isdigit() and not REF.fullmatch(str(args[index])):
            args[index] = await resolve(self.agent.shell._get_http(), kind, args[index])
            command = render(key, args, kwargs)
        for option in ('assistant', 'a'):
            value = kwargs.get(option)
            if key.startswith('test.') and isinstance(value, str) and not value.isdigit() and not REF.fullmatch(value):
                kwargs[option] = await resolve(self.agent.shell._get_http(), 'assistant', value)
                command = render(key, args, kwargs)
        if key in {'assistant.create', 'assistant.update'} and kwargs.get('rag_collections') and not REF.fullmatch(str(kwargs['rag_collections'])):
            kwargs['rag_collections'] = ','.join([await resolve(self.agent.shell._get_http(), 'kb', value.strip())
                                                for value in kwargs['rag_collections'].split(',') if value.strip()])
            command = render(key, args, kwargs)
        return command

    async def prepare(self, payload, *, extend=False):
        """Validate a proposal. Nothing is executed here; a refusal leaves everything as it was."""
        if self.rejections >= PLAN_ATTEMPTS:
            raise ValueError(f'{PLAN_ATTEMPTS} proposals were refused in this turn and no further one is accepted now. '
                             'Nothing was executed. Tell the user what is blocking and ask how to proceed.')
        try:
            plan = await self._prepare(payload, extend=extend)
        except ValueError:
            self.rejections += 1
            raise
        self.rejections = 0
        return plan

    def repeated_creation(self, key, command):
        """The journal entry of an identical creation already completed in this task, so that a corrected or
        repeated plan cannot make a second knowledge base, import or assistant."""
        if not (key.endswith('.create') or key.startswith('moodle.import.')) or any(REF.fullmatch(t) for t in shlex.split(command)):
            return None
        return next((e for e in self.state['journal'] if e['task_id'] == self.task['id'] and e['status'] == 'completed'
                     and canonical(e['command']) == canonical(command)), None)

    def writes(self):
        """What this task has changed or tried to change, from the journal: the truth to plan a retry from."""
        rows = []
        for entry in self.state['journal']:
            if entry['task_id'] != self.task['id']:
                continue
            result = entry.get('result') if isinstance(entry.get('result'), dict) else {}
            rows.append({'step_id': entry.get('step_id'), 'operation': prepare_command(entry['command'])[0], 'status': entry['status'],
                         'result': {k: result[k] for k in ('id', 'kb_id', 'library_id', 'assistant_id', 'batch_id', 'import_id', 'name') if k in result}})
        return rows

    async def _prepare(self, payload, *, extend=False):
        if not self.enabled:
            raise ValueError('Enable Auto in this conversation to prepare a batch plan.')
        if not isinstance(payload, dict) or set(payload) - {'title', 'steps', 'assistant_calls', 'tool_estimate', 'evaluate', 'report'}:
            raise ValueError('Plan fields: title, steps, assistant_calls, tool_estimate, evaluate, report')
        title = payload.get('title')
        if not isinstance(title, str) or not 1 <= len(title) <= 250:
            raise ValueError('Provide a short plan title')
        current = self.task.get('plan')
        if extend and (not current or current.get('status') not in {'approved', 'running'}):
            raise ValueError('There is no active plan to extend')
        if extend and current['expires'] < stamp():
            raise ValueError('The previous approval expired. Cancel it and prepare a fresh review of the remaining work.')
        if extend and current.get('report_id'):
            raise ValueError('This plan already has its final report. Finish it before preparing further work.')
        if not extend and current and current.get('status') in {'approved', 'running', 'uncertain'}:
            raise ValueError('Finish or reconcile the current plan before preparing another one.')
        problem = report_problem(payload.get('report', current.get('report') if extend else None))
        if problem:
            raise ValueError(f'{problem[0]}: {problem[1]}')
        raw = payload.get('steps', [])
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STEPS:
            raise ValueError(f'Provide 1..{MAX_STEPS} concrete steps')
        steps, calls, writes = copy.deepcopy(current['steps']) if extend else [], 0, False
        for step in steps:
            if step['status'] == 'pending':
                key, _, kwargs, _ = prepare_command(substitute(step['command'], steps, preview=True))
                calls += call_count(key, kwargs)
        only_granted_reviews = extend and current.get('evaluate', False)
        for position, item in enumerate(raw):
            # A refusal names its step, so that a correction touches that step and nothing else.
            label = item['id'] if isinstance(item, dict) and isinstance(item.get('id'), str) and STEP_ID.fullmatch(item['id']) else f'#{position + 1}'
            try:
                entry, key, kwargs = await self._step(item, steps)
            except ValueError as error:
                raise ValueError(f'Step {label}: {error}') from None
            writes = writes or mutation(key, kwargs)
            calls += call_count(key, kwargs)
            steps.append(entry)
            if only_granted_reviews:
                only_granted_reviews = (key == 'test.evaluate' and not entry.get('after')
                                        and self.covered(entry['command']))
        plan = await self._finish_proposal(payload, extend, current, title, steps, calls, writes)
        if (only_granted_reviews and plan['report'] == current.get('report')
                and payload.get('assistant_calls', 0) <= self.task['call_limit']):
            # Never execute commands as a side effect of validating a plan. The
            # original grant still checks each run, assistant and verdict.
            raise ValueError('These evaluations are already approved. Use lamb test evaluate directly for '
                             'each remaining answer in this plan, then finish the approved work.')
        return plan

    async def check_case(self, command, args, steps):
        """A test run in a plan names a test that exists, or the test an earlier step saves, by its id (#578).

        Seen on 29 November 2026: plans that ran `--case @add_case.case_id` or `--case office-hours` (the
        title of the test the plan saved) were approved, the step failed, and LEGATUS asked for a second
        and a third approval to recover. Caught here, the plan is corrected before the teacher sees it."""
        tokens = shlex.split(command)
        value = None
        for index, token in enumerate(tokens):
            if token in ('--case', '--scenario', '-s') and index + 1 < len(tokens):
                value = tokens[index + 1]
            elif token.startswith(('--case=', '--scenario=')):
                value = token.split('=', 1)[1]
        if value is None:
            return
        savers = {}
        for step in steps:
            try:
                step_key, step_args, step_kwargs, _ = prepare_command(substitute(step['command'], steps, preview=True))
            except ValueError:
                continue
            if step_key == 'test.add':
                titles = {str(t) for t in (step_args[1] if len(step_args) > 1 else None, step_kwargs.get('title')) if t}
                savers[step['id']] = titles
        reference = REF.fullmatch(value)
        if reference:
            name, path = reference.groups()
            if name in savers and path != '.id':
                raise ValueError(f'the test that step {name} saves is referred to as @{name}.id, not @{name}{path}')
            return
        reader = getattr(self.agent.shell, 'test_case_ids', None)
        known = await reader(args[0]) if reader and args else None
        if known is None or value in known:
            return  # cannot be checked here, or it exists
        named = next((name for name, titles in savers.items() if value in titles), None)
        if named:
            raise ValueError(f"'{value}' is the title of the test that step {named} saves; run it with --case @{named}.id")
        hint = f' To run the test a step of this plan saves, use --case @{next(iter(savers))}.id.' if savers else ''
        raise ValueError(f"assistant {args[0]} has no saved test '{value}'; list its tests with lamb test cases {args[0]}.{hint}")

    async def _step(self, item, steps):
        """Validate one step against the installed contracts. Returns its saved form; raises on the first problem."""
        if not isinstance(item, dict) or set(item) - {'id', 'title', 'command', 'after', 'when'}:
            raise ValueError('Each step has id, title, command, optional after and when=success|failure|always')
        identifier = item.get('id', '')
        if not isinstance(identifier, str) or not STEP_ID.fullmatch(identifier) or any(s['id'] == identifier for s in steps):
            raise ValueError('Step IDs must be unique lowercase identifiers')
        command = item.get('command', '')
        if not isinstance(command, str) or len(command) > 30000:
            raise ValueError('Invalid step command')
        after, when = item.get('after'), item.get('when', 'success')
        problem = dependency_problem(after, when, {step['id'] for step in steps})
        if problem:
            raise ValueError(f'{problem[0]}: {problem[1]}')
        preview = substitute(command, steps, preview=True)
        shell = self.agent.shell
        try:
            key, args, kwargs, help_requested = prepare_command(preview, shell.allowlist)
        except ValueError:
            # A command that may never be a plan step is refused for that reason, not for its options (ANA-07).
            key = ActionAuthorizer().resolve_action_key(preview)
            runnable = (key in COMMAND_CONTRACTS and (shell.allowlist is None or key.split('.')[0] in shell.allowlist)
                        and (shell.allowed_commands is None or key in shell.allowed_commands))
            refusal = plan_step_refusal(key) if runnable else None
            if refusal:
                raise ValueError(refusal) from None
            raise
        allowed = shell.allowed_commands
        if allowed is not None and key not in allowed:
            raise ValueError(f'{key} is outside your role')
        refusal = plan_step_refusal(key, help_requested)
        if refusal:
            raise ValueError(refusal)
        # Values supplied by an earlier step are only known at execution.
        # Let the normal server validation handle those once they exist.
        if key == 'rubric.create' and not any(REF.fullmatch(t) for t in shlex.split(command)):
            from lamb.aac.liteshell.commands import check_new_rubric
            check_new_rubric(args[0], kwargs)
        if key == 'test.run' and not any(k in kwargs for k in ('case', 'scenario', 's')):
            raise ValueError('Plan test runs need --case ID or --case @earlier_step.id; list cases first. This freezes the selected set.')
        if key == 'test.run':
            await self.check_case(command, args, steps)
        command = await self.normalize(command)
        key, args, kwargs, _ = prepare_command(substitute(command, steps, preview=True))
        entry = {**item, 'command': command, 'title': str(item.get('title', identifier))[:250],
                 'when': when, 'status': 'pending'}
        # Freeze concrete external reviews at preparation, just like an exact action.
        if key in {'moodle.folder.stop', 'moodle.folder.finish', 'moodle.folder.retry'}:
            raise ValueError('Batch controls require concrete targets before plan approval. Use them separately.')
        if key.startswith('moodle.') and mutation(key, kwargs):
            if preview != shlex.join(shlex.split(command)) and any(REF.fullmatch(t) for t in shlex.split(command)):
                if key in {'moodle.import.file', 'moodle.import.course'}:
                    raise ValueError('External writes require concrete targets before plan approval. '
                                     'For a whole resource (even one PDF), replace library creation and import '
                                     'with one moodle import course step using the inventory module and new_library name. '
                                     'For a subset, create the Library separately first. Use an existing owned Library ID directly.')
                raise ValueError('External writes require concrete targets before plan approval')
            entry['review'] = await self.review(key, kwargs)
        done = self.repeated_creation(key, command)
        if done:
            result = done.get('result') if isinstance(done.get('result'), dict) else {}
            known = {k: result[k] for k in ('id', 'kb_id', 'library_id', 'assistant_id', 'batch_id', 'import_id', 'name') if k in result}
            raise ValueError(f'this task already completed the same creation ({key}); its result is {json.dumps(known)}. '
                             'Use that resource instead of creating it again.')
        return entry, key, kwargs

    async def _finish_proposal(self, payload, extend, current, title, steps, calls, writes):
        ceiling = payload.get('assistant_calls', max(LIMIT, self.task['calls'] + calls))
        if type(ceiling) is not int or not self.task['calls'] + calls <= ceiling <= MAX_CALLS:
            raise ValueError('assistant_calls must cover the cumulative task calls, including all possible branches, up to 200')
        evaluate = payload.get('evaluate', current.get('evaluate', False) if extend else False)
        report = payload.get('report', current.get('report') if extend else None)
        if extend and ((current.get('evaluate') and not evaluate) or (current.get('report') and not report)):
            raise ValueError('An extension retains the existing evaluation and report requirements. Cancel the old task explicitly if its outcome has changed.')
        if type(evaluate) is not bool:
            raise ValueError('evaluate must be boolean; it covers only runs created by this plan')
        if report is not None:
            report = dict(report)
            report['assistant_id'] = await self._assistant(report['assistant_id'])
            if report.get('analysis_id'):
                report['analysis_id'] = str(uuid.UUID(report['analysis_id']))
                await self.agent.shell._get_http().get(f"/creator/analytics/assistant/{report['assistant_id']}/analysis-reports/{report['analysis_id']}", params={'draft': True})
        estimate = payload.get('tool_estimate', len(steps))
        if type(estimate) is not int or not 1 <= estimate <= MAX_TOOLS:
            raise ValueError('tool_estimate must be 1..250')
        if len(steps) > MAX_STEPS:
            raise ValueError('The combined plan exceeds 50 steps')
        return {'id': str(uuid.uuid4()), 'title': title, 'steps': steps, 'assistant_calls': ceiling,
                'tool_estimate': estimate, 'evaluate': evaluate, 'report': report,
                'needs_approval': writes or (evaluate and not (extend and current.get('evaluate'))) or
                    (report is not None and (not extend or report != current.get('report'))) or ceiling > self.task['call_limit'],
                'created_at': stamp(), 'expires': stamp() + 86400, 'status': 'prepared',
                'evaluated': list(current.get('evaluated', [])) if extend else [],
                **({'report_id': current['report_id']} if extend and current.get('report_id') else {}),
                **({'previous_plan_id': current['id']} if extend else {})}

    async def _assistant(self, identifier):
        from lamb.aac.resource_names import resolve, unwrap
        identifier = await resolve(self.agent.shell._get_http(), 'assistant', identifier)
        unwrap(await self.agent.shell._get_http().get(f'/creator/assistant/get_assistant/{identifier}'))
        return identifier

    async def review(self, key, kwargs):
        import asyncio
        if not getattr(self.agent.shell, 'moodle', None):
            raise ValueError('Moodle is unavailable')
        if key == 'moodle.assign.grade':
            return await asyncio.to_thread(self.agent.shell.moodle.prepare_grade, kwargs)
        from lamb.moodle.document_contract import IMPORT_KEYS
        if key.removeprefix('moodle.') in IMPORT_KEYS:
            return await asyncio.to_thread(self.agent.shell.moodle.prepare_import, key.removeprefix('moodle.'), kwargs)
        return None

    def approve(self, plan):
        if plan['expires'] < stamp():
            raise ValueError('Plan expired. Prepare a fresh review.')
        self.task['plan'] = copy.deepcopy(plan)
        self.task['plan']['status'] = 'approved'
        self.task['call_limit'] = max(self.task['call_limit'], plan['assistant_calls'])
        self.task['status'] = 'active'
        self.save()

    def evaluation_allowed(self, args, kwargs=None):
        from lamb.aac.approvals import assistant_argument
        plan = self.task.get('plan') or {}
        if not self.enabled or plan.get('status') not in {'approved', 'running'} or not plan.get('evaluate') or len(args) not in {2, 3}:
            return False
        if args[0] in plan['evaluated'] or args[0] not in answered_runs(plan):
            # The approval covers the answers this plan produced, not runs a step listed or debugged.
            return False
        # test.evaluate accepts RUN ASSISTANT VERDICT, the older RUN VERDICT ASSISTANT and --assistant;
        # a plan counts the evaluation whichever order saved it.
        if not set(args[1:]) & {'good', 'bad', 'mixed'}:
            return False
        assistant = str(assistant_argument('test.evaluate', args, kwargs or {}))
        return any(str(r.get('id')) == args[0] and str(r.get('assistant_id')) == assistant
                   for step in plan['steps'] for r in runs(step.get('result')) if step.get('status') == 'completed')

    def report_spec(self):
        """A missing or completed report cannot be repaired by another approval card."""
        plan = self.task.get('plan') or {}
        if plan.get('report_id'):
            raise ValueError('This plan already saved its report. Use lamb plan status to find it.')
        if not plan.get('report'):
            raise ValueError('This plan has no report. If a report was requested, include title and assistant_id in the plan report field.')
        if plan.get('status') not in {'approved', 'running'}:
            raise ValueError('This plan is no longer active. Check lamb plan status.')
        return plan['report']

    def covered(self, command):
        key, args, kwargs, _ = prepare_command(command)
        plan = self.task.get('plan') or {}
        if not self.enabled or plan.get('status') not in {'approved', 'running'} or plan.get('expires', 0) < stamp():
            return False
        if self.executing:
            recovering = self.executing.get('after') if self.executing.get('when') in {'failure', 'always'} else None
            return canonical(command) == canonical(substitute(self.executing['command'], plan['steps'], recovering=recovering))
        if key == 'test.evaluate':
            return self.evaluation_allowed(args, kwargs)
        if key == 'report.save':
            return bool(plan.get('report')) and not plan.get('report_id')
        return False

    async def execute_plan(self):
        plan = self.task.get('plan')
        if not self.enabled or not plan or plan['status'] not in {'approved', 'running'} or plan['expires'] < stamp():
            raise ValueError('There is no approved executable plan')
        plan['status'] = 'running'
        for step in plan['steps']:
            if step['status'] in {'completed', 'failed', 'skipped'}:
                continue
            if step['status'] in {'running', 'uncertain'}:
                plan['status'] = 'uncertain'
                self.save()
                raise ValueError(f"Step {step['id']} has an uncertain outcome. Inspect saved resources before any retry; no write was repeated.")
            prior = next((s for s in plan['steps'] if s['id'] == step.get('after')), None)
            if prior and ((step['when'] == 'success' and prior['status'] != 'completed') or
                          (step['when'] == 'failure' and prior['status'] != 'failed')):
                step['status'] = 'skipped'
                self.save()
                continue
            try:
                # Only a step declared as the answer to a failure may read a step that completed in part.
                recovering = step.get('after') if step.get('when') in {'failure', 'always'} else None
                command = substitute(step['command'], plan['steps'], recovering=recovering)
                step['status'] = 'running'
                self.executing = step
                self.save()
                await self.progress()
                from types import SimpleNamespace
                tool = SimpleNamespace(id='plan_' + step['id'], function=SimpleNamespace(
                    name='execute_command', arguments=json.dumps({'command': command})))
                result = await self.agent._execute_tool(tool)
                if result.get('awaiting_user_confirmation'):
                    step['status'] = 'pending'
                    self.save()
                    return self.answer(plan, success=False, pending_approval=True)
                uncertain = any(e['status'] == 'uncertain' and belongs(e, step, plan) for e in self.state['journal'])
                data = result.get('data')
                # An import that ingested some files and not others did not succeed: nothing is built on it (#568).
                partial = bool(result.get('success')) and isinstance(data, dict) and data.get('status') == 'partial'
                step['status'] = 'uncertain' if uncertain else 'failed' if partial else 'completed' if result.get('success') else 'failed'
                step['result'] = data
                step['error'] = result.get('error')
                if partial and not uncertain:
                    step['partial'] = True
                    step['error'] = (f"Completed only in part ({json.dumps(data.get('counts', {}))}). The steps that depend on it were not run. "
                                     'Report what is missing; resume or repair it before anything is built on its result.')
                if uncertain:
                    plan['status'] = 'uncertain'
                    self.save()
                    return self.answer(plan, success=False, uncertain=step['id'])
            except Exception as error:
                step.update(status='failed', error=str(error))
            except BaseException:
                step['status'] = 'uncertain'
                plan['status'] = 'uncertain'
                raise
            finally:
                self.executing = None
                self.save()
            await self.progress()
        pending = unevaluated(plan) if plan.get('evaluate') else []
        actions = ["Read actual results"]
        if pending:
            actions.append(f"evaluate runs {', '.join(pending)} (debug runs need no evaluation)")
        if plan.get('report') and not plan.get('report_id'):
            if plan['report'].get('analysis_id'):
                actions.append('save the activity analysis with lamb report save --json using content and exact reviewed_labels')
            else:
                actions.append('save with lamb report save --content TEXT (LAMB attaches answered runs automatically)')
        actions.append('run lamb plan finish')
        return self.answer(plan, plan_id=plan['id'], next=', then '.join(actions) + '.')

    def answer(self, plan, **fields):
        """What the model gets back from a plan. Whole when it fits in one result. A larger one would be cut to a
        preview with a reference that LAMB always refuses for a plan, so each step then keeps its state, the
        identifiers it returned and the command that shows the rest (#574)."""
        from lamb.aac.result_store import encode, RESULT_BYTES
        whole = {**fields, 'steps': plan['steps']}
        if len(encode(whole)) <= RESULT_BYTES - 256:
            return whole
        if 'next' in fields:
            fields['next'] = ('The results are too large to return here and are not kept for lamb result read. `read` is the command '
                              'that shows a step\'s full result: run it by itself, it changes nothing. ' + fields['next'])
        return {**fields, 'steps': [self.outcome(plan, step) for step in plan['steps']]}

    def outcome(self, plan, step):
        out = {k: step[k] for k in ('id', 'title', 'status', 'error', 'partial') if step.get(k) not in (None, '')}
        result, found = step.get('result'), runs(step.get('result'))
        if found:
            out['runs'] = [{'id': r['id'], 'case': r['scenario_id'],
                            'read': f"lamb test run-detail {r['id']} --assistant {r['assistant_id']}"} for r in found]
        elif isinstance(result, dict):
            out['result'] = {k: str(result[k])[:160] if isinstance(result[k], str) else result[k] for k in IDENTIFIERS
                             if isinstance(result.get(k), (str, int, float)) and result[k] != ''}
        if step.get('status') == 'completed' and not found:
            try:
                command = substitute(step['command'], plan['steps'])
                key = prepare_command(command)[0]
                if (self.agent.authorizer.check(key) == 'auto' and key != 'assistant.chat'
                        and not key.startswith(('plan.', 'report.', 'change.', 'notebook.'))):
                    out['read'] = command
            except (ValueError, TypeError, KeyError):
                pass
        return out

    async def snapshot(self, key, args):
        http = self.agent.shell._get_http()
        if key == 'assistant.update':
            return await http.get(f'/creator/aac/assistants/{args[0]}/snapshot')
        if key == 'test.update':
            return await http.get(f'/creator/assistant/{args[0]}/tests/scenarios/{args[1]}')
        if key == 'kb.update':
            return await http.get(f'/creator/knowledgebases/kb/{args[0]}')
        if key == 'test.add':
            return await http.get(f'/creator/assistant/{args[0]}/tests/scenarios')
        if key == 'test.run':
            return []  # The journal ID is the idempotent test request ID; read back that exact run.
        return None

    async def cost(self, command):
        key, args, kwargs, _ = prepare_command(command)
        cost = call_count(key, kwargs)
        batch = None
        if key == 'test.run' and not any(k in kwargs for k in ('case', 'scenario', 's')):
            from lamb.aac.resource_names import unwrap
            raw = unwrap(await self.agent.shell._get_http().get(f'/creator/assistant/{args[0]}/tests/scenarios'))
            batch = raw if isinstance(raw, list) else raw.get('scenarios', [])
            cost *= len(batch)
        return cost, batch

    async def execute(self, command, *, confirmed=False, review=None, batch_snapshot=None):
        key, args, kwargs, help_requested = prepare_command(command)
        # Syntax discovery must never create a journal entry for a write or spend a grant.
        if help_requested and key.startswith('moodle.'):
            return await self.agent.shell.execute(command)
        if key in CONTROL or key == 'report.save':
            return await self.agent.shell.execute(command, confirmed=confirmed, review=review)
        if self.task['tools'] >= MAX_TOOLS:
            return ShellResult(False, error='Task reached its technical tool limit. Completed work is saved; no further action executed.')
        cost, batch = await self.cost(command) if batch_snapshot is None else (len(batch_snapshot) * call_count(key, kwargs), batch_snapshot)
        if self.task['calls'] + cost > self.task['call_limit']:
            return ShellResult(False, error='Assistant-call allowance would be exceeded. Prepare a plan with a larger cumulative assistant_calls limit before dispatch.')
        writes = mutation(key, kwargs)
        if writes and any(e['status'] in {'running', 'uncertain'} and canonical(e['command']) == canonical(command)
                          for e in self.state['journal']):
            return ShellResult(False, error='An earlier identical write has an uncertain outcome. Run plan reconcile before retrying.')
        before = await self.snapshot(key, args) if writes else None
        entry = {'id': str(uuid.uuid4()), 'command': command, 'task_id': self.task['id'],
                 'step_id': self.executing['id'] if self.executing else None,
                 'actor': self.agent.shell.user_email, 'organization_id': self.agent.shell.organization_id,
                 'plan_id': (self.task.get('plan') or {}).get('id'), 'approved': confirmed,
                 'created_at': stamp(), 'status': 'running', 'before': before, 'after': None}
        if writes:
            self.state['journal'].append(entry)
            if self.executing:
                self.executing['entry_id'] = entry['id']
        if key == 'test.run':
            self.agent.shell.knowledge['test_request_id'] = entry['id']
            entry['request_ids'] = []
        self.task['tools'] += 1
        # A batch reserves the full allowance, but increments actual attempts one by one.
        if batch is None:
            self.task['calls'] += cost
        # Persist reservations and intent before an HTTP call, including before an uncertain crash.
        self.save()
        try:
            if self.executing:
                self.agent.shell.approved = (self.task.get('plan') or {}).get('names')
            if batch is None:
                if key == 'test.run':
                    entry['request_ids'].append(entry['id'])
                    self.save()
                result = await self.agent.shell.execute(command, confirmed=confirmed, review=review)
            else:
                responses = []
                for case in batch:
                    request_id = str(uuid.uuid4())
                    entry['request_ids'].append(request_id)
                    self.agent.shell.knowledge['test_request_id'] = request_id
                    self.task['calls'] += call_count(key, kwargs)
                    self.save()
                    result = await self.agent.shell.execute(render(key, args, {**kwargs, 'case': case['id']}), confirmed=confirmed)
                    if result.success:
                        responses.extend(result.data if isinstance(result.data, list) else [result.data])
                    else:
                        responses.append({'scenario_id': case['id'], 'error': result.error})
                    await self.progress()
                result = ShellResult(True, data={'runs': responses, 'count': len(responses)})
            entry.update(status='completed' if result.success else 'failed', result=result.data, error=result.error)
            if not result.success and any(part in (result.error or '').casefold() for part in ('timed out', 'timeout', 'http error', 'api error (5')):
                entry['status'] = 'uncertain'
            if writes and before is not None and result.success:
                entry['after'] = await self.snapshot(key, args)
            if key == 'change.restore' and result.success:
                entry.update(before=result.data.get('before'), after=result.data.get('after'))
            if result.success and key == 'test.evaluate' and self.evaluation_allowed(args, kwargs):
                self.task['plan']['evaluated'].append(args[0])
            return result
        except BaseException:
            entry['status'] = 'uncertain'
            raise
        finally:
            self.agent.shell.knowledge.pop('test_request_id', None)
            self.save()
            await self.progress()

    async def handle(self, key, args, kwargs):
        if key == 'plan.cancel':
            if self.task.get('plan'):
                self.task['plan']['status'] = 'cancelled'
            self.task['status'] = 'cancelled'
            self.save()
            return {'status': 'cancelled', 'message': 'No further steps will run. Completed changes and uncertain outcomes remain recorded; cancellation does not undo them.'}
        if key == 'plan.reconcile':
            return await self.reconcile()
        if key == 'plan.allow-calls':
            ceiling = int(args[0])
            if not 1 <= ceiling <= MAX_CALLS:
                raise ValueError('Call allowance must be 1..200')
            self.task['call_limit'] = max(ceiling, self.task['call_limit'])
            self.save()
            return self.public()
        if key == 'plan.status':
            return {**self.public(), 'plan_detail': self.task.get('plan'), 'writes': self.writes()}
        if key == 'plan.execute':
            return await self.execute_plan()
        if key == 'plan.finish':
            plan = self.task.get('plan')
            if plan:
                if any(s['status'] in {'pending', 'running', 'uncertain'} for s in plan['steps']):
                    raise ValueError('Plan has unfinished or uncertain steps; report partial progress and resolve them first.')
                if plan.get('report') and not plan.get('report_id'):
                    raise ValueError('Save the requested report before finishing.')
                if plan.get('evaluate'):
                    missing = unevaluated(plan)
                    if missing:
                        raise ValueError('Evaluate the actual remaining runs before finishing: ' + ', '.join(missing))
            if kwargs:
                from lamb.aac.frontend import READS, destination
                target = destination([kwargs.get('resource', ''), kwargs.get('id', '')], {'tab': kwargs['tab']} if 'tab' in kwargs else {})
                await self.agent.shell._get_http().get(READS[target['resource']] + target['id'])
                self.task['result'] = {'title': plan['title'] if plan else '', 'destination': target}
            if plan:
                plan['status'] = 'completed'
            self.task['status'] = 'completed'
            self.save()
            await self.progress()
            return self.public()
        if key in {'change.list', 'change.get'}:
            # Historical values use the same current resource checks as the UI.
            visible = await self.agent.shell._get_http().get(f'/creator/aac/sessions/{self.agent.session_id}/changes')
            allowed = {e['id'] for e in visible}
            entries = [e for e in self.state['journal'] if e['id'] in allowed]
            if key == 'change.get':
                entry = next((e for e in entries if e['id'] == args[0]), None)
                if entry is None:
                    raise ValueError('Change not found in this session')
                return entry
            return [{k: e[k] for k in ('id', 'action', 'status', 'created_at')} for e in visible]
        if key == 'change.restore':
            entry = next((e for e in self.state['journal'] if e['id'] == args[0]), None)
            if not entry or entry['status'] != 'completed' or not entry.get('before') or not entry.get('after'):
                raise ValueError('This change has no complete restorable snapshot')
            oldkey, oldargs, _kw, _ = prepare_command(entry['command'])
            if oldkey != 'assistant.update':
                raise ValueError('Automatic restoration currently supports assistant fields. Inspect the recorded values for this change.')
            return await self.agent.shell._get_http().post(f'/creator/aac/assistants/{oldargs[0]}/restore', json={
                'session_id': self.agent.session_id, 'change_id': entry['id']})
        if key == 'report.save':
            plan = self.task.get('plan') or {}
            spec = self.report_spec()
            if any(s['status'] in {'pending', 'running', 'uncertain'} for s in plan['steps']):
                raise ValueError('Resolve the remaining plan steps before saving the final report.')
            missing = unevaluated(plan) if plan.get('evaluate') else []
            if missing:
                raise ValueError('Evaluate these runs before saving the final report: ' + ', '.join(missing)
                                 + '. Debug runs and runs a step only listed need no evaluation.')
            # Structured input preserves Markdown newlines without guessing at
            # whether literal backslash sequences in source text are escapes.
            # The approved draft selects the evidence source. A test plan has
            # no access to student conversations through this command.
            analysis = bool(spec.get('analysis_id'))
            unused = False
            if 'json' in kwargs:
                if 'content' in kwargs or 'reviewed' in kwargs:
                    raise ValueError('Use --json or --content/--reviewed, not both')
                try:
                    payload = json.loads(kwargs['json'])
                except json.JSONDecodeError:
                    raise ValueError(report_json_problem(kwargs['json'])) from None
                if not isinstance(payload, dict) or set(payload) - {'content', 'reviewed_chat_ids', 'reviewed_labels'}:
                    raise ValueError('Report JSON accepts content and reviewed_chat_ids or reviewed_labels only')
                if not analysis and ('reviewed_chat_ids' in payload or 'reviewed_labels' in payload):
                    unused = True
                    payload = {'content': payload.get('content')}
                if 'reviewed_chat_ids' in payload and 'reviewed_labels' in payload:
                    raise ValueError('Choose reviewed_chat_ids or reviewed_labels, not both')
                content = payload.get('content', '')
                reviewed = payload.get('reviewed_chat_ids', [])
            else:
                content = kwargs.get('content', '')
                unused = not analysis and 'reviewed' in kwargs
                reviewed = json.loads(kwargs.get('reviewed', '[]')) if analysis else []
            if not isinstance(content, str) or not 1 <= len(content) <= 100000:
                raise ValueError('Report content must be 1..100000 characters')
            if not isinstance(reviewed, list) or any(not isinstance(v, str) for v in reviewed):
                raise ValueError('reviewed_chat_ids must be a list of conversation IDs')
            assistant_id = await self._assistant(spec['assistant_id'])
            if analysis:
                path = f"/creator/analytics/assistant/{assistant_id}/analysis-reports/{spec['analysis_id']}"
                # A previous POST may have committed before the session lost its connection.
                # Read under current access before resolving labels or considering a retry.
                receipt = await self.agent.shell._get_http().get(path, params={'draft': 'true'})
            if 'json' in kwargs and 'reviewed_labels' in payload:
                labels = payload['reviewed_labels']
                if not spec.get('analysis_id') or not isinstance(labels, list) or any(not isinstance(v, str) for v in labels):
                    raise ValueError('reviewed_labels requires an activity analysis and a list of exact Conversation labels')
                references = {ref['label']: ref['chat_id'] for ref in receipt.get('evidence', [])}
                if any(label not in references for label in labels):
                    raise ValueError('Unknown reviewed label. Reread the receipt and use its exact Conversation labels.')
                reviewed = [references[label] for label in labels]
            if analysis and 'content' not in receipt and not plan.get('partial_review_checked'):
                # JAP ANA-13, 2 December: a Full audit of 50 read one page (12) and its prose said 50.
                plan['partial_review_checked'] = True
                self.save()
                provided = len(receipt.get('evidence', []))
                if provided and len(set(reviewed)) < provided:
                    raise ValueError(PARTIAL_REVIEW.format(reviewed=len(set(reviewed)), provided=provided))
            report = {'id': str(uuid.uuid4()), 'title': spec['title'], 'content': content,
                      'task_id': self.task['id'], 'created_at': stamp(),
                      'destination': {'resource': 'assistant', 'id': assistant_id, 'tab': 'tests'},
                      'run_ids': answered_runs(plan),
                      'calls': self.task['calls'], 'tools': self.task['tools']}
            if analysis:
                if 'content' in receipt:
                    if (receipt.get('title'), receipt['content'], receipt.get('reviewed_chat_ids')) != (
                            spec['title'], content, sorted(set(reviewed))):
                        raise ValueError('The analysis was already saved with different content. Read it before preparing another report.')
                    report = receipt
                else:
                    report = await self.agent.shell._get_http().post(path,
                        json={'title': spec['title'], 'content': content, 'reviewed_chat_ids': reviewed})
                report = {**report, 'task_id': self.task['id'], 'kind': 'activity-analysis'}
            self.state['reports'].append(report)
            plan['report_id'] = report['id']
            self.save()
            await self.progress()
            if unused:
                return {**report, 'notice': 'Ignored conversation fields. This report uses only the approved plan’s answered runs.'}
            return report
        if key == 'report.get':
            report = next((r for r in self.state['reports'] if r['id'] == args[0]), None)
            if not report:
                raise ValueError('Report not found in this session')
            await self._assistant(report['destination']['id'])
            if report.get('kind') == 'activity-analysis':
                return await self.agent.shell._get_http().get(f"/creator/analytics/assistant/{report['assistant_id']}/analysis-reports/{report['id']}")
            return report
        raise ValueError('Unsupported task command')

    async def reconcile(self):
        """Read back supported interrupted operations. Ambiguous outcomes stay blocked."""
        plan = self.task.get('plan') or {}
        for entry in self.state['journal']:
            if entry['status'] not in {'running', 'uncertain'}:
                continue
            key, args, kwargs, _ = prepare_command(entry['command'])
            if entry.get('before') is None:
                continue
            current = await self.snapshot(key, args)
            result = None
            if key == 'assistant.update':
                fields = {'name': 'name', 'n': 'name', 'description': 'description', 'd': 'description',
                          'system_prompt': 'system_prompt', 'prompt_template': 'prompt_template', 'rag_top_k': 'RAG_Top_k'}
                if not set(kwargs) <= fields.keys():
                    continue
                expected = dict(entry['before']['fields'])
                expected.update({fields[k]: int(v) if k == 'rag_top_k' else v for k, v in kwargs.items()})
                if current['fields'] == expected:
                    result = {'assistant_id': int(args[0])}
                elif current['revision'] == entry['before']['revision']:
                    entry['status'] = 'failed'
            elif key == 'test.run' and len(entry.get('request_ids', [])) == 1:
                from lamb.aac.liteshell.http_client import APIResponseError
                try:
                    result = await self.agent.shell._get_http().get(f'/creator/assistant/{args[0]}/tests/runs/{entry["request_ids"][0]}')
                except APIResponseError as error:
                    # Absence is not proof of failure: the original completion may still be running.
                    if error.status_code != 404:
                        raise
            elif key == 'test.add' and isinstance(current, list) and isinstance(entry['before'], list):
                before_ids = {item['id'] for item in entry['before']}
                candidates = [item for item in current if item['id'] not in before_ids]
                from lamb.aac.liteshell.commands import _messages
                candidates = [i for i in candidates if i.get('title') == (args[1] if len(args) > 1 else kwargs.get('title', 'Test case'))
                              and i.get('messages') == _messages(kwargs)
                              and i.get('expected_behavior', '') == kwargs.get('expected', kwargs.get('e', ''))]
                if len(candidates) == 1:
                    result = candidates[0]
            if result is not None:
                entry.update(status='completed', result=result, after=current, reconciled_at=stamp())
            step = next((s for s in plan.get('steps', []) if belongs(entry, s, plan)), None)
            if step and entry['status'] in {'completed', 'failed'}:
                step.update(status=entry['status'], result=result)
        if plan.get('status') == 'uncertain' and not any(s['status'] in {'running', 'uncertain'} for s in plan['steps']):
            plan['status'] = 'running'
        self.save()
        return self.public()


PARTIAL_REVIEW = ('Not saved yet: this analysis provided {provided} conversations and the report declares {reviewed} reviewed. '
                  'If the teacher asked for all of them, read the remaining pages of the analysis result first '
                  '(each page names the next one in next_command) and add their labels to reviewed_labels. '
                  'If you stop at {reviewed}, the report must say that {reviewed} of {provided} were reviewed and must not '
                  'describe the others as reviewed. Then save again; this check runs once per report.')


def belongs(entry, step, plan):
    """Is this the saved record of this step? Another plan can use the same name for a different step."""
    if step.get('entry_id'):
        return step['entry_id'] == entry['id']
    return entry.get('step_id') == step['id'] and entry.get('plan_id') == plan.get('id')  # Saved before 1.0.


IDENTIFIERS = ('id', 'name', 'title', 'status', 'kb_id', 'library_id', 'assistant_id', 'batch_id', 'import_id', 'count', 'total')


def call_count(key, kwargs):
    """A debug run assembles the prompt and calls no model, so it uses none of the allowance."""
    debug = kwargs.get('debug', kwargs.get('bypass', kwargs.get('b')))
    return int(key in {'assistant.chat', 'test.run'} and debug not in (True, 'true'))


def answered_runs(plan):
    """Runs whose answer an evaluating plan asks to have assessed. Only a test run that calls the model produces
    one: a debug run assembles the prompt and has no answer, and a step that lists or reads earlier runs
    produces none. A step whose command no longer parses keeps its runs, so the gate never loosens by error."""
    found = []
    for step in plan['steps']:
        try:
            key, _, kwargs, _ = prepare_command(substitute(step['command'], plan['steps'], preview=True))
        except ValueError:
            key, kwargs = 'test.run', {}
        if key == 'test.run' and call_count(key, kwargs):
            found += [r['id'] for r in runs(step.get('result')) if r['id'] not in found]
    return found


def unevaluated(plan):
    return [run for run in answered_runs(plan) if run not in set(plan['evaluated'])]


def runs(value):
    if isinstance(value, dict) and 'runs' in value:
        value = value['runs']
    values = value if isinstance(value, list) else [value]
    return [v for v in values if isinstance(v, dict) and v.get('id') and v.get('assistant_id') and 'scenario_id' in v]


def render(key, args, kwargs):
    tokens = ['lamb', *key.split('.'), *map(str, args)]
    for name, value in kwargs.items():
        for item in value if isinstance(value, list) else [value]:
            flag = '--' + name.replace('_', '-')
            if item is True:
                tokens.append(flag)
            elif not isinstance(item, bool) and str(item).startswith('-') and not re.fullmatch(r'-\d+(\.\d+)?', str(item)):
                # --name=TEXT keeps a text that starts with a dash from being read as an option (#568).
                tokens.append(f'{flag}={item}')
            else:
                tokens += [flag, str(item).lower() if isinstance(item, bool) else str(item)]
    return shlex.join(tokens)
