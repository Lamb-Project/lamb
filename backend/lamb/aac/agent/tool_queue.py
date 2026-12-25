"""Queue a tool call whose policy is "ask": build the pending action and its approval card (#600).

Split out of AgentLoop._execute_tool. The functions take the agent explicitly.
prepare_command is still read from lamb.aac.agent.loop at call time, so patches on it keep working.
"""

from __future__ import annotations


def _loop():
    from lamb.aac.agent import loop
    return loop


async def queue_action(agent, tool_call, command, action_key, parsed_args, parsed_kwargs, decision) -> dict:
    """Queue the command for the user's approval; nothing is executed. Returns the tool result.

    Precondition: the caller has already decided the policy is "ask" (AgentLoop._execute_tool
    checks "never" first). This function does not re-check the policy."""
    prepared_plan = decision.prepared_plan
    call_limit = decision.call_limit
    batch_snapshot = decision.batch_snapshot
    interpretations = decision.interpretations
    if agent.pending_action:
        return {"success": False, "awaiting_user_confirmation": True,
                "error": "An action is already awaiting confirmation"}
    review = None
    if action_key == 'moodle.import.finish':
        import shlex
        lookup = 'moodle import status ' + shlex.quote(parsed_kwargs['import_id'])
        current = await agent.shell.execute(lookup)
        if not current.success or current.data.get('can_continue') is False or current.data.get('status') == 'completed':
            # No remaining safe write means there is no approval to request.
            agent._record_audit(command, action_key, current.success, current.elapsed_ms, current)
            return dict(current.to_dict(), action_executed=False)
    if action_key == "moodle.assign.grade":
        import asyncio
        try:
            review = await asyncio.to_thread(agent.shell.moodle.prepare_grade, parsed_kwargs)
        except Exception as exc:
            return {"success": False, "error": str(exc)}
    from lamb.moodle.document_contract import IMPORT_KEYS
    if action_key.removeprefix('moodle.') in IMPORT_KEYS and action_key.startswith('moodle.'):
        import asyncio
        try:
            review = await asyncio.to_thread(agent.shell.moodle.prepare_import, action_key.removeprefix('moodle.'), parsed_kwargs)
        except Exception as exc:
            return {'success': False, 'error': str(exc)}
    # Queue the command, don't execute
    import uuid
    agent.pending_action = {
        "nonce": str(uuid.uuid4()),
        "command": command,
        "action_key": action_key,
        "machine_translation_interpretations": [dict(item) for item in interpretations],
        "tool_call_id": tool_call.id,
    }
    if prepared_plan:
        agent.pending_action['plan'] = prepared_plan
        # The plan card names the assistants of its test steps (#588).
        subjects, names = {}, {}
        for step in prepared_plan.get('steps', []):
            try:
                step_key, step_args, step_kwargs, _ = _loop().prepare_command(step['command'])
            except Exception:
                continue
            if step_key.startswith(('kb.', 'library.')) and hasattr(agent.shell, 'resource_names') and len(names) < 40:
                found = await agent.shell.resource_names(step_key, step_args)
                names |= found if isinstance(found, dict) else {}
            if not step_key.startswith('test.'):
                continue
            from lamb.aac.approvals import assistant_argument
            assistant = assistant_argument(step_key, list(step_args or []), dict(step_kwargs or {}))
            if assistant and str(assistant) not in subjects and len(subjects) < 20:
                subject = await agent._test_subject(step_key, step_args, step_kwargs)
                if subject:
                    subjects[str(assistant)] = subject['assistant']
        if subjects:
            agent.pending_action['subjects'] = subjects
        if names:
            agent.pending_action['names'] = names
    if call_limit is not None:
        agent.pending_action['call_limit'] = call_limit
    if batch_snapshot is not None:
        agent.pending_action['batch_snapshot'] = batch_snapshot
    if action_key.startswith('test.'):
        # The card names the assistant, not its number (#588).
        subject = await agent._test_subject(action_key, parsed_args, parsed_kwargs)
        if subject:
            agent.pending_action['subject'] = subject
    if action_key.startswith(('kb.', 'library.')) and hasattr(agent.shell, 'resource_names'):
        names = await agent.shell.resource_names(action_key, parsed_args)
        if isinstance(names, dict) and names:
            agent.pending_action['names'] = names
    if action_key == 'change.restore' and agent.auto_work:
        entry = next((e for e in agent.auto_work.state['journal'] if e['id'] == parsed_args[0]), None)
        if entry:
            agent.pending_action['change_review'] = {'before': entry.get('before'), 'after': entry.get('after')}
    if agent.auto_work:
        agent.auto_work.save()
    if review is not None:
        agent.pending_action['moodle_review'] = review
    agent._record_audit(command, action_key, True, 0, None, queued=True)
    attempt = agent.take_unguided()
    if attempt:
        # A separate, opaque ID correlates the two trace entries. The approval
        # nonce and command arguments stay out of usage reports.
        attempt = {**attempt, 'attempt_id': uuid.uuid4().hex}
        agent.pending_action['unguided'] = attempt
        agent.note_unguided(attempt, 'awaiting_approval')
    if agent.session_logger:
        agent.session_logger.log("action_queued", {
            "command": command,
            "action_key": action_key,
        })
    return {
        "success": True,
        "awaiting_user_confirmation": True,
        "action": action_key,
        "command": command,
        "machine_translation_interpretations": interpretations,
        "message": (
            "This action needs user approval. Briefly describe what will change (1-2 lines). "
            "Then ask for confirmation IN THE USER'S LANGUAGE using a yes/no format. "
            "Do NOT use numbered options. Examples by language:\n"
            "  English: **Approve? (y)es / (n)o / tell me more**\n"
            "  Spanish: **Confirmar? (s)i / (n)o / cuéntame más**\n"
            "  Catalan: **Confirmar? (s)í / (n)o / explica'm més**\n"
            "  Basque: **Onartu? (b)ai / (e)z / gehiago kontatu**\n"
            "Use the language you have been speaking in this conversation."
        ),
    }
