"""Policy for one tool call: auto, ask or never, and what the decision carries (#600).

Split out of AgentLoop._execute_tool. The functions take the agent explicitly.
Names that _execute_tool used to resolve from lamb.aac.agent.loop (DEFAULT_POLICY,
ShellResult) are still read from that module at call time, so patches on it keep working.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


def _loop():
    from lamb.aac.agent import loop
    return loop


@dataclass
class PolicyDecision:
    """What the policy step decided for a command that was not refused outright."""
    policy: str
    prepared_plan: dict | None = None
    call_limit: int | None = None
    batch_snapshot: Any = None
    covered: bool = False
    interpretations: list = field(default_factory=list)


async def decide_policy(agent, command, action_key, parsed_args, parsed_kwargs, help_requested) -> dict | PolicyDecision:
    """The authorizer's policy, adjusted by the LEGATUS task (plans, grants, call limits) and by
    unreviewed translations. Returns a dict when the call ends here, else a PolicyDecision."""
    policy = "auto" if help_requested else agent.authorizer.check(action_key)
    if action_key.startswith('admin.'):
        # A task grant, Auto mode or custom auto policy cannot approve unseen
        # administrative differences. Preparing the exact review is separate
        # from executing it, which only the human confirmation path can do.
        if policy == 'never':
            return PolicyDecision(policy='never')
        return PolicyDecision(policy='ask' if action_key == 'admin.propose' and not help_requested else 'auto')
    prepared_plan = None
    call_limit = None
    batch_snapshot = None
    covered = False
    if agent.auto_work and not help_requested:
        from lamb.aac.auto_work import mutation, MAX_CALLS
        try:
            if action_key in {'plan.prepare', 'plan.extend'}:
                try:
                    proposed = json.loads(parsed_kwargs.get('json', '{}'))
                except json.JSONDecodeError:
                    agent.auto_work.rejections += 1
                    raise ValueError('The plan after --json is not valid JSON, so it was not read. Nothing was executed. Call the '
                                     'prepare_plan tool, which takes the title and each step as fields.') from None
                prepared_plan = await agent.auto_work.prepare(proposed, extend=action_key == 'plan.extend')
                if not prepared_plan['needs_approval']:
                    agent.auto_work.approve(prepared_plan)
                    return {'success': True, 'data': agent.auto_work.public(), 'message': 'Read-only plan ready. Execute it now; no approval needed.'}
            elif action_key == 'plan.allow-calls':
                ceiling = int(parsed_args[0])
                if not 1 <= ceiling <= MAX_CALLS:
                    raise ValueError('Call allowance must be 1..200')
                if ceiling <= agent.auto_work.task['call_limit']:
                    policy = 'auto'
            covered = agent.auto_work.covered(command)
            if policy != 'never' and covered:
                policy = 'auto'
            elif mutation(action_key, parsed_kwargs) and policy != 'never':
                policy = 'ask'
            anticipated, batch_snapshot = await agent.auto_work.cost(command)
            if agent.auto_work.task['calls'] + anticipated > MAX_CALLS:
                return {'success': False, 'error': 'The task exceeds its technical limit of 200 assistant calls. Completed work is saved.'}
            if agent.auto_work.task['calls'] + anticipated > agent.auto_work.task['call_limit'] and policy != 'never':
                policy = 'ask'
                call_limit = agent.auto_work.task['calls'] + anticipated
        except (ValueError, TypeError) as error:
            return {'success': False, 'error': str(error)}
    interpretations = (agent.skill_state or {}).get('translation_interpretations', [])
    # Even otherwise automatic resource writes require a reviewed interpretation.
    translated_writes = {key for key, value in _loop().DEFAULT_POLICY.items() if value == 'ask'} | {
        'test.add', 'test.run', 'test.evaluate', 'assistant.chat', 'session.rename'}
    if interpretations and policy == 'auto' and not help_requested and action_key in translated_writes and not covered and (not agent.auto_work or mutation(action_key, parsed_kwargs)):
        policy = 'ask'
    return PolicyDecision(policy=policy, prepared_plan=prepared_plan, call_limit=call_limit,
                          batch_snapshot=batch_snapshot, covered=covered, interpretations=interpretations)


def skill_gate(agent, command, action_key, parsed_args, parsed_kwargs, help_requested, policy) -> dict | None:
    """skill.load runs here, and a command whose workflow recipe is required loads it first.
    Returns the dict that ends the call, or None to go on."""
    if agent.skill_state is not None and not help_requested:
        if agent.pending_action and action_key == "skill.load":
            return {"success": False, "error": "Resolve the pending confirmation before switching workflows."}
        try:
            if action_key == "skill.load":
                context = dict(agent.skill_state.get("context", {}))
                if "assistant" in parsed_kwargs or "a" in parsed_kwargs:
                    context["assistant_id"] = parsed_kwargs.get("assistant", parsed_kwargs.get("a"))
                if "language" in parsed_kwargs:
                    context["language"] = parsed_kwargs["language"]
                text = agent.activate_skill(parsed_args[0], context)
                agent._record_audit(command, action_key, True, 0, _loop().ShellResult(True, data={"skill_id": agent.skill_state["skill_id"]}))
                return {"success": True, "data": text, "action_executed": False, "skill_loaded": agent.skill_state["skill_id"]}
            if policy != "never" and not agent.pending_action and not (agent.auto_work and agent.auto_work.executing):
                instructions = agent.required_skill(action_key, parsed_args, parsed_kwargs)
                if instructions:
                    agent._record_audit(command, action_key, False, 0, _loop().ShellResult(False, error="Required workflow loaded; command not executed."))
                    return {"success": False, "error": "The workflow recipe for this command was loaded first. The command was NOT executed yet. Read the recipe, then run the command again if it still applies.",
                            "skill_loaded": agent.skill_state["skill_id"], "instructions": instructions}
        except ValueError as error:
            return {"success": False, "error": str(error)}
    return None
