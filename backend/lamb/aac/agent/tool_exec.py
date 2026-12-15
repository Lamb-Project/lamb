"""Execute a tool call whose policy is "auto", then audit and log it (#600).

Split out of AgentLoop._execute_tool. The functions take the agent explicitly.
ShellResult and adopt_created are still read from lamb.aac.agent.loop at call time,
so patches on that module keep working.
"""

from __future__ import annotations


def _loop():
    from lamb.aac.agent import loop
    return loop


async def execute_action(agent, command, action_key, covered) -> dict:
    """Run the command through the LEGATUS task or the shell. Returns the tool result.

    Precondition: the caller has already decided the policy is "auto" (AgentLoop._execute_tool
    returns for "never" and queues "ask" before calling this). Calling it otherwise bypasses approval."""
    attempt = agent.take_unguided()
    try:
        if agent.auto_work:
            review = agent.auto_work.executing.get('review') if agent.auto_work.executing else None
            result = await agent.auto_work.execute(command, confirmed=covered, review=review)
        else:
            result = await agent.shell.execute(command)
    except Exception as error:
        result = _loop().ShellResult(False, error=str(error), command=command)
    except BaseException:
        agent.note_unguided(attempt, 'interrupted')
        agent._record_interrupted(command, action_key)
        raise
    _loop().adopt_created(agent, action_key, result)
    from lamb.aac.learning_scenarios import current_selection
    await current_selection(agent, action_key, result)
    agent._record_audit(command, action_key, result.success, result.elapsed_ms, result)
    partial = isinstance(result.data, dict) and result.data.get('status') == 'partial'
    agent.note_unguided(attempt, 'succeeded' if result.success and not partial else 'failed')
    if agent.session_logger:
        agent.session_logger.log_tool_call(
            command=command,
            success=result.success,
            elapsed_ms=result.elapsed_ms,
            data=result.data,
            error=result.error,
        )

    # Special handling for skill.load — return the skill prompt to legacy direct callers
    # The actual injection happens through the normal tool result flow (no direct conversation manipulation)
    if action_key == "skill.load" and result.success and isinstance(result.data, dict):
        skill_data = result.data
        parts = []
        parts.append(
            f"Skill '{skill_data.get('name', '?')}' loaded MID-CONVERSATION. "
            f"Follow these instructions from now on, but do NOT restart the conversation. "
            f"Do NOT greet the user again. Do NOT repeat any startup analysis. "
            f"Continue naturally from where you were — the user already told you what they need. "
            f"CRITICAL: The skill instructions below are in English for clarity, but you MUST "
            f"CONTINUE responding in the SAME LANGUAGE you were using before. Do NOT switch to English."
        )
        parts.append(f"\n--- SKILL INSTRUCTIONS ---\n{skill_data.get('prompt', '')}")

        return {"success": True, "data": "\n".join(parts)}

    return result.to_dict()
