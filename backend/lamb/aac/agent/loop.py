"""Agent loop: LLM reasoning + liteshell tool execution + authorization.

The loop:
1. Check for pending action from previous turn — if user approved, execute it
2. User sends message
3. Build context: system prompt + conversation history + user message
4. Call LLM with tool definitions
5. If LLM returns tool calls:
   a. For each tool call, check authorization policy
   b. "auto" → execute immediately
   c. "ask" → queue action, return description to LLM, STOP loop after LLM responds
   d. "never" → return error to LLM
6. If LLM returns text → return to user
"""

from __future__ import annotations

import json
import re
import anyio
from contextlib import aclosing
import time
import uuid
from dataclasses import dataclass, field
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator

from openai import AsyncOpenAI

from lamb.aac.authorization import ActionAuthorizer, classify_user_confirmation
from lamb.aac.authorization import DEFAULT_POLICY  # noqa: F401  tool_policy reads it from this module, where tests may patch it
from lamb.aac.liteshell.shell import LiteShell, ShellResult, prepare_command
from lamb.aac.context_metrics import ContextSizeError, is_context_rejection, request_sizes, usage_counts
from lamb.aac.context_budget import BudgetSizeError, OutputLimitError, observe, prepare as prepare_request
from lamb.aac.session_logger import SessionLogger
from lamb.aac.learning_scenarios import adopt_created
from lamb.aac.skill_routing import SkillRouting, catalogue_prompt
from lamb.aac.agent.summarize import summarize_result as _summarize_result
from lamb.aac.agent.tool_policy import decide_policy, skill_gate
from lamb.aac.agent.tool_queue import queue_action
from lamb.aac.agent.tool_exec import execute_action
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="AAC")

from lamb.aac.pack_loader import load_pack
DEFAULT_SYSTEM_PROMPT = load_pack().text('persona.md')  # an agent given no pack speaks as the stable one

# Bounded process-local capability cache, keyed by endpoint and model, never token.
_STREAM_USAGE_UNSUPPORTED = OrderedDict()

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "execute_command",
            "description": (
                "Execute a LAMB CLI command. Returns structured JSON data. "
                "Examples: 'lamb assistant list', 'lamb rubric get <uuid>', "
                "'lamb assistant create \"My Tutor\" --system-prompt \"You are...\" --llm MODEL_FROM_CONFIG'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The CLI command to execute",
                    }
                },
                "required": ["command"],
            },
        },
    }
]
# A plan is given as fields, not as commands quoted inside JSON inside a command (#568).
from lamb.aac.structured import PLAN_TOOL
TOOL_DEFINITIONS.append(PLAN_TOOL)


def model_command(tool_call: Any) -> str:
    """The command a tool call stands for, for labels and saved results. Empty when it cannot be read."""
    try:
        if tool_call.function.name == "prepare_plan":
            return "lamb plan extend" if json.loads(tool_call.function.arguments).get("extend") is True else "lamb plan prepare"
        command = json.loads(tool_call.function.arguments).get("command", "")
        return command if isinstance(command, str) else ""
    except (ValueError, AttributeError, TypeError):
        return ""


def unparsed_command_error(command: str, error: str) -> str:
    """Say what is wrong with a command that could not even be split, instead of the parser's two words."""
    if error not in ("No closing quotation", "No escaped character"):
        return error
    if _parse_action_key(command) in ("plan.prepare", "plan.extend"):
        return ("The command text has an unbalanced quotation mark, so it could not be read. Nothing was executed and "
                "nothing changed. Do not shorten, rename or rewrite the content to work around this: call the "
                "prepare_plan tool instead, which takes the title and each step as fields and needs no quoting.")
    return ("The command text has an unbalanced quotation mark, so it could not be read. Nothing was executed. "
            "Send the same command again with every quoted value closed; keep the text as you intended it.")

# Human-readable descriptions for tool calls shown during streaming
_TOOL_LABELS = {
    "analytics.chats": "Reading assistant chats",
    "analytics.chat-detail": "Reading assistant chat-detail",
    "analytics.stats": "Reading assistant stats",
    "analytics.timeline": "Reading assistant timeline",
    "assistant.list": "Loading assistants",
    "assistant.list-shared": "Loading shared assistants",
    "assistant.get": "Reading assistant config",
    "assistant.config": "Checking available options",
    "assistant.debug": "Running pipeline debug",
    "assistant.create": "Creating assistant",
    "assistant.update": "Updating assistant",
    "assistant.publish": "Publishing assistant",
    "assistant.unpublish": "Unpublishing assistant",
    "assistant.delete": "Deleting assistant",
    "assistant.move": "Checking what an assistant uses",
    "assistant.move-prepare": "Building new knowledge bases",
    "assistant.move-switch": "Changing to the new knowledge bases",
    "assistant.move-back": "Going back to the old material",
    "rubric.list": "Loading rubrics",
    "rubric.get": "Reading rubric",
    "kb.list": "Loading knowledge bases",
    "kb.get": "Reading knowledge base",
    "kb.documents": "Checking the documents of a knowledge base",
    "kb.add": "Adding documents to a knowledge base",
    "kb.passages": "Reading passages",
    "kb.query": "Searching a knowledge base",
    "library.list": "Loading libraries",
    "library.items": "Loading documents",
    "library.item": "Reading a document's details",
    "library.figures": "Reading the figures of a document",
    "library.update-item": "Correcting a document",
    "library.summarize": "Asking for a summary of a document",
    "library.describe-figure": "Asking for the description of a figure",
    "assistant.list-published": "Loading published assistants",
    "template.list": "Loading templates",
    "assistant.chat": "Chatting with assistant",
    "test.cases": "Loading test cases",
    "test.case-detail": "Reading test case",
    "test.delete-case": "Deleting test case",
    "test.scenarios": "Loading test cases",
    "test.add": "Creating test case",
    "test.update": "Updating test case",
    "test.run": "Running tests",
    "test.runs": "Loading test results",
    "test.evaluate": "Recording evaluation",
    "skill.list": "Loading available skills",
    "skill.load": "Switching to skill",
    "session.rename": "Renaming session",
    "docs.index": "Loading documentation index",
    "docs.read": "Reading documentation",
}


def _parse_action_key(cmd: str) -> str:
    """Extract action key (e.g., 'assistant.get') from a command string."""
    tokens = cmd.strip().split()
    if tokens and tokens[0] == "lamb":
        tokens = tokens[1:]
    if len(tokens) >= 2 and not tokens[1].startswith("-"):
        return f"{tokens[0]}.{tokens[1]}"
    elif tokens:
        return tokens[0]
    return ""


def _describe_tool_call(tc: Any) -> str:
    """Extract a human-readable description from a tool call."""
    try:
        cmd = model_command(tc)
        key = _parse_action_key(cmd)
        label = _TOOL_LABELS.get(key, cmd[:50])
        # Add bypass note if present
        if "--bypass" in cmd or "--debug" in cmd:
            label += " (pipeline debug)"
        return label
    except Exception:
        return "Executing command"


def _extract_artifacts(cmd: str, result: Any) -> list[dict]:
    """Extract affected LAMB resources from a command string + result."""
    tokens = cmd.strip().split()
    if tokens and tokens[0] == "lamb":
        tokens = tokens[1:]
    if len(tokens) < 2:
        return []

    if tokens[:3] == ['moodle', 'chart', 'submissions'] and getattr(result, 'success', False):
        return [{'type': 'chart', 'id': result.data['chart_id'], 'title': result.data['title']}]
    if tokens[0] == 'moodle':
        from lamb.moodle.audit import command_artifacts
        return command_artifacts(cmd, result)

    resource_type = tokens[0]  # assistant, rubric, kb, test, template, model
    subcommand = tokens[1] if not tokens[1].startswith("-") else ""

    # Map subcommands to actions
    action_map = {
        "get": "read", "list": "read", "list-public": "read",
        "config": "read", "debug": "debug", "export": "read",
        "create": "create", "update": "update", "delete": "delete",
        "publish": "publish", "unpublish": "unpublish",
        "run": "test", "runs": "read", "run-detail": "read",
        "add": "create", "evaluate": "evaluate",
        "scenarios": "read",
    }
    action = action_map.get(subcommand, "read")

    # Find the resource ID (first positional arg after subcommand)
    resource_id = None
    for t in tokens[2:]:
        if not t.startswith("-"):
            resource_id = t
            break

    # For create actions, try to get the ID from the result
    if action == "create" and result and hasattr(result, "data") and isinstance(result.data, dict):
        created_id = result.data.get("assistant_id") or result.data.get("id")
        if created_id:
            resource_id = str(created_id)

    # For test commands, the resource type is the assistant being tested
    if resource_type == "test" and resource_id:
        return [{"type": "assistant", "id": resource_id, "action": action}]

    if resource_id:
        return [{"type": resource_type, "id": resource_id, "action": action}]
    elif resource_type != "help":
        return [{"type": resource_type, "id": None, "action": action}]

    return []


@dataclass
class AgentLoop(SkillRouting):
    """The AAC agent loop.

    Attributes:
        shell: LiteShell instance for command execution.
        llm_client: AsyncOpenAI client (configured with org's API key).
        model: Model identifier.
        authorizer: Action authorization policy.
        system_prompt: Agent system prompt.
        max_tool_rounds: Max consecutive tool-call rounds.
        conversation: Full conversation history.
        session_logger: Optional JSONL logger.
        pending_action: Queued write command awaiting user confirmation.
    """
    shell: LiteShell
    llm_client: AsyncOpenAI
    model: str
    authorizer: ActionAuthorizer = field(default_factory=ActionAuthorizer)
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    max_tool_rounds: int = 10
    conversation: list[dict] = field(default_factory=list)
    session_logger: SessionLogger | None = None
    pending_action: dict | None = None
    approval_owner: str | None = None
    approval_preferences: dict = field(default_factory=dict)
    approval_decision: str | None = None
    interactive_approvals: bool = False
    tool_audit: list[dict] = field(default_factory=list)
    skill_state: dict | None = None
    pack: Any = None
    session_id: str = ""  # current AAC session ID (for self-referencing commands like session.rename)
    auto_work: Any = None
    checkpoint: Any = None

    _turn_id: str = field(default="", init=False)
    _tool_rounds: int = field(default=0, init=False)

    def load_skills(self, skills_dir: Path | str) -> None:
        """Load the compact catalogue only; workflow bodies are activated on demand."""
        self.system_prompt += catalogue_prompt()

    async def chat(self, user_message: str) -> str:
        """Send a user message and return the assistant's text response.

        Handles pending actions, authorization, and the full tool-calling loop.
        """
        # Step 1: Handle pending action from previous turn
        if self.pending_action:
            result_text = await self._resolve_pending_action(user_message)
            if result_text is not None:
                # The pending action was resolved (approved or rejected).
                # Now run the agent loop so the LLM can react to the result.
                return await self._run_agent_loop()

        if self.skill_state is not None:
            self.skill_state['last_user_input'] = user_message
        # Step 2: Normal flow — add user message and run loop
        if self.session_logger:
            self.session_logger.log_user_message(user_message)
        self.conversation.append({"role": "user", "content": user_message})
        return await self._run_agent_loop()

    async def _run_agent_loop(self) -> str:
        parts = []
        async for event in self._run_agent_events(streaming=False):
            if isinstance(event, str):
                parts.append(event)
        return "".join(parts)

    async def chat_stream(self, user_message: str) -> AsyncIterator[dict | str]:
        """Like chat() but streams events.

        Yields:
            dict: status events {"status": "...", "command": "..."}
            str: text content chunks from the final LLM response
        """
        if self.pending_action:
            action_events = []
            result_text = await self._resolve_pending_action(user_message, action_events)
            for event in action_events:
                yield event
            if result_text is not None:
                async with aclosing(self._run_agent_loop_stream()) as events:
                    async for event in events:
                        yield event
                return

        if self.skill_state is not None:
            self.skill_state['last_user_input'] = user_message
        if self.session_logger:
            self.session_logger.log_user_message(user_message)
        self.conversation.append({"role": "user", "content": user_message})
        async with aclosing(self._run_agent_loop_stream()) as events:
            async for event in events:
                yield event

    async def _run_agent_loop_stream(self) -> AsyncIterator[dict | str]:
        async with aclosing(self._run_agent_events(streaming=True)) as events:
            async for event in events:
                yield event

    def _preflight(self, kwargs, request_id):
        budget = getattr(self.llm_client, "_lamb_context_budget", None)
        if not isinstance(budget, dict):
            return None
        estimate = prepare_request(kwargs, budget, self.skill_state, base_url=getattr(self.llm_client, "base_url", None))
        if self.session_logger and self.session_logger.enabled:
            self.session_logger.log("context_preflight", {
                "turn_id": self._turn_id, "request_id": request_id, "tool_round": self._tool_rounds,
                **estimate, **request_sizes(kwargs, [{}] + self.conversation),
            })
        if not estimate["allowed"]:
            raise BudgetSizeError(self.skill_state)
        return estimate

    async def _request_message(self, messages: list[dict], tools_enabled: bool,
                               streaming: bool) -> AsyncIterator[dict | str]:
        """One provider request, with the same message result for both consumers."""
        kwargs = {"model": self.model, "messages": messages}
        if tools_enabled:
            kwargs.update(tools=TOOL_DEFINITIONS, tool_choice="auto")
        # Only OpenAI knows this option. Ollama and older models keep their contract.
        driver = getattr(self.llm_client, '_lamb_aac_driver', {})
        if tools_enabled and isinstance(driver, dict) and driver.get('provider') == 'openai':
            from lamb.aac.helper_model import tool_options
            kwargs.update(tool_options(self.model))
        if streaming:
            kwargs['stream'] = True
            endpoint = getattr(self.llm_client, 'base_url', None)
            driver_key = (str(endpoint), self.model) if endpoint is not None else None
            if not getattr(self.llm_client, '_lamb_no_stream_usage', False) and driver_key not in _STREAM_USAGE_UNSUPPORTED:
                kwargs['stream_options'] = {"include_usage": True}
        request_id = str(uuid.uuid4())
        estimate = self._preflight(kwargs, request_id)
        prefix_preserved = self.record_request_prefix(messages, TOOL_DEFINITIONS if tools_enabled else None)
        observation = {'usage': None, 'request_id': request_id, 'estimate': estimate}
        started = time.monotonic()
        outcome = 'interrupted'
        slog = self.session_logger
        if slog and slog.enabled:
            slog.log('context_request', {**request_sizes(kwargs, [{}] + self.conversation), 'request_id': request_id,
                'turn_id': self._turn_id, 'model': self.model, 'streaming': streaming,
                'tool_round': self._tool_rounds, 'tools_enabled': tools_enabled,
                'prefix_preserved': prefix_preserved})
        try:
            async with aclosing(self._provider_message(kwargs, tools_enabled, streaming, observation)) as events:
                async for event in events:
                    yield event
            outcome = 'completed'
        except OutputLimitError:
            outcome = 'output_limited'
            raise
        except BudgetSizeError:
            outcome = 'preflight_rejected'
            raise
        except Exception as error:
            outcome = 'context_rejected' if is_context_rejection(error) else 'error'
            if outcome == 'context_rejected':
                raise ContextSizeError(self.skill_state) from error
            raise
        finally:
            if observation["estimate"]:
                observe(self.skill_state, self.llm_client._lamb_context_budget,
                        observation["estimate"], observation["usage"], kwargs)
            if slog:
                slog.log('context_response', {'request_id': observation['request_id'], 'turn_id': self._turn_id,
                    'elapsed_ms': round((time.monotonic()-started)*1000, 1),
                    'outcome': outcome, 'usage': observation['usage']})

    async def _provider_message(self, kwargs, tools_enabled, streaming, observation):
        if not streaming:
            response = await self.llm_client.chat.completions.create(**kwargs)
            observation['usage'] = usage_counts(getattr(response, 'usage', None))
            if getattr(response.choices[0], "finish_reason", None) == "length":
                raise OutputLimitError(self.skill_state)
            message = response.choices[0].message
            yield {"_message": {
                "role": "assistant", "content": message.content or "",
                "tool_calls": [{"id": tc.id, "type": "function", "function": {
                    "name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in (message.tool_calls or [])],
            }}
            return

        try:
            stream = await self.llm_client.chat.completions.create(**kwargs)
        except Exception as error:
            from lamb.aac.context_metrics import unsupported_stream_usage
            if 'stream_options' not in kwargs or not unsupported_stream_usage(error):
                raise
            self.llm_client._lamb_no_stream_usage = True
            endpoint = getattr(self.llm_client, 'base_url', None)
            if endpoint is not None:
                _STREAM_USAGE_UNSUPPORTED[(str(endpoint), self.model)] = True
                while len(_STREAM_USAGE_UNSUPPORTED) > 128:
                    _STREAM_USAGE_UNSUPPORTED.popitem(last=False)
            if self.session_logger:
                self.session_logger.log('context_response', {'request_id': observation['request_id'],
                    'turn_id': self._turn_id, 'outcome': 'unsupported_stream_options', 'usage': None})
            observation['request_id'] = str(uuid.uuid4())
            kwargs = {k: v for k, v in kwargs.items() if k != 'stream_options'}
            observation['estimate'] = self._preflight(kwargs, observation['request_id'])
            if self.session_logger and self.session_logger.enabled:
                self.session_logger.log('context_request', {**request_sizes(kwargs, [{}] + self.conversation),
                    'request_id': observation['request_id'], 'turn_id': self._turn_id, 'model': self.model,
                    'streaming': streaming, 'tool_round': self._tool_rounds, 'tools_enabled': tools_enabled})
            stream = await self.llm_client.chat.completions.create(**kwargs)
        text = ""
        calls = {}
        try:
            async for chunk in stream:
                usage = usage_counts(getattr(chunk, "usage", None))
                if usage is not None:
                    observation["usage"] = usage
                if not chunk.choices:
                    continue
                if getattr(chunk.choices[0], "finish_reason", None) == "length":
                    raise OutputLimitError(self.skill_state)
                delta = chunk.choices[0].delta
                if delta.content:
                    text += delta.content
                    # A tool-bearing message can claim success before its command
                    # is even authorized. Hold prose until we know whether this
                    # message is an answer or a tool proposal.
                    if not tools_enabled:
                        yield delta.content
                for part in (getattr(delta, "tool_calls", None) or []):
                    index = getattr(part, "index", None)
                    if index is not None:
                        key = ("index", index)
                    elif getattr(part, "id", None):
                        key = next((k for k,v in calls.items() if v["id"] == part.id), ("id", part.id))
                    elif len(calls) == 1:
                        key = next(iter(calls))
                    else:
                        raise ValueError("Ambiguous streaming tool call: provider omitted both index and id")
                    call = calls.setdefault(key, {
                        "id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                    if part.id:
                        call["id"] = part.id
                    if part.function:
                        if part.function.name:
                            call["function"]["name"] += part.function.name
                        if part.function.arguments:
                            call["function"]["arguments"] += part.function.arguments
        finally:
            with anyio.CancelScope(shield=True):
                await stream.close()
        yield {"_message": {"role": "assistant", "content": text,
                             "tool_calls": list(calls.values())}}

    async def _run_agent_events(self, streaming: bool) -> AsyncIterator[dict | str]:
        """Preserve interrupted output and keep tool-call history resumable."""
        from lamb.aac.language import append_turn_language
        self._turn_id = str(uuid.uuid4())
        self._tool_rounds = 0
        self.announce_linked_context()
        append_turn_language(self)
        partial = ''
        completed = False
        outcome = 'interrupted'
        start = len(self.conversation)
        events = self._generate_agent_events(streaming)
        try:
            async for event in events:
                if isinstance(event, str):
                    partial += event
                elif event.get('status') in ('thinking', 'tool', 'tool_done'):
                    partial = ''
                yield event
            completed = True
            outcome = 'completed'
        except Exception:
            outcome = 'error'
            raise
        finally:
            if self.session_logger:
                self.session_logger.log('context_turn', {'turn_id': self._turn_id, 'outcome': outcome,
                    'tool_rounds': self._tool_rounds, 'round_limit': self.max_tool_rounds,
                    'round_limit_reached': self._tool_rounds >= self.max_tool_rounds})
            try:
                with anyio.CancelScope(shield=True):
                    await events.aclose()
            finally:
                if not completed:
                    messages = self.conversation[start:]
                    answered = {m.get('tool_call_id') for m in messages if m.get('role') == 'tool'}
                    for message in messages:
                        for call in message.get('tool_calls', []):
                            if call['id'] not in answered:
                                self.conversation.append({'role': 'tool', 'tool_call_id': call['id'], 'content': json.dumps({
                                    'success': False, 'interrupted': True,
                                    'error': 'Turn interrupted. Execution outcome may be unknown. Read back state before retrying a write.'})})
                                answered.add(call['id'])
                    last = self.conversation[-1] if self.conversation else {}
                    if partial and not (last.get('role') == 'assistant' and last.get('content') == partial):
                        self.conversation.append({'role': 'assistant', 'content': partial})
                    # A partial response is visible in history but does not close
                    # the turn for projection. Persist only the affected indexes.
                    if partial and self.skill_state is not None:
                        interrupted = [i for i in range(start, len(self.conversation))
                                       if self.conversation[i].get("role") == "tool"]
                        if interrupted:
                            self.skill_state.setdefault("interrupted_tool_indexes", []).extend(interrupted)

    async def _generate_agent_events(self, streaming: bool) -> AsyncIterator[dict | str]:
        """Shared legacy turn control; transport does not change tool semantics."""
        from lamb.aac.turn_projection import for_turn

        projection = await for_turn(self.conversation, self.skill_state, self.shell)
        reduction_logged = False
        tool_rounds = 0
        announced_nudge = False  # at most one 'act or say what blocks you' follow-up per turn
        listing_nudge = False  # at most one 'pages of this listing were skipped' follow-up per turn
        while True:
            if self.pending_action:
                from lamb.aac.approvals import explain_pending_action
                yield {"status": "thinking"}
                await explain_pending_action(self)
                from lamb.aac.language import confirmation_fallback, translation_confirmation, documentation_fallback_notice, pending_decision_notice
                prefix = pending_decision_notice(self) if getattr(self, '_pending_undecided', False) else ''
                self._pending_undecided = False
                text = prefix + confirmation_fallback(self) + documentation_fallback_notice(self) + translation_confirmation(self)
                self.conversation.append({"role": "assistant", "content": text})
                if self.session_logger:
                    self.session_logger.log_agent_response(text)
                yield text
                from lamb.aac.approval_controls import card
                yield {"status": "approval", "approval": card(self.pending_action, self.skill_state)}
                return
            yield {"status": "thinking"}
            round_limit = 80 if self.auto_work and self.auto_work.enabled else self.max_tool_rounds
            tools_enabled = tool_rounds < round_limit and not self.pending_action
            if not tools_enabled:
                from lamb.aac.language import budget_notice, budget_model_note
                notice = budget_notice(self)
                # Persist before yielding: even a failed final request leaves the
                # execution boundary visible and the evidence available to resume.
                # The model reads a neutral note instead: the displayed wording made
                # models refuse later turns, which have a fresh budget.
                self.conversation.append({"role": "assistant", "content": notice,
                                          "_aac_model_content": budget_model_note(self.max_tool_rounds)})
                if self.session_logger:
                    self.session_logger.log_agent_response(notice)
                yield notice
                # The notice is already saved; interrupted provider text starts
                # a new partial response rather than duplicating that notice.
                yield {"status": "thinking"}
            from lamb.aac.result_store import provider_messages
            conversation = provider_messages(self.conversation, projection.replacements)
            if projection.replacements and self.session_logger and not reduction_logged:
                self.session_logger.log("context_reduction", {"turn_id": self._turn_id, **projection.metrics()})
                reduction_logged = True
            if self.pack and self.skill_state.get('brief'):
                from lamb.aac.glossary import model_messages
                conversation = model_messages(conversation, self.skill_state['brief']['glossary'])
            messages = [{"role": "system", "content": self.system_prompt}] + conversation
            if getattr(self, '_followup_note', None):
                messages.append({"role": "system", "content": self._followup_note})
                self._followup_note = None
            if not tools_enabled:
                # Request-local, never stored as an instruction that could disable
                # tools again when this conversation is resumed on a later turn.
                messages.append({"role": "system", "content":
                    "This turn's tool-round budget is exhausted. No more tools may run this turn. "
                    "The application has already displayed the budget notice; do not repeat it. "
                    "Answer from the evidence already returned: distinguish supported findings, "
                    "unresolved questions and the next useful check. Missing work is not evidence "
                    "that source data is unavailable. Do not invent a completion percentage. "
                    "If the evidence already answers the request, say so without inventing remaining work. "
                    "Otherwise offer continuation in this same conversation. Continuation grants "
                    "neither write approval nor broader permissions. Keep the response concise."})
            message = None
            async with aclosing(self._request_message(messages, tools_enabled, streaming)) as events:
                async for event in events:
                    if isinstance(event, dict) and "_message" in event:
                        message = event["_message"]
                    else:
                        yield event
            if message is None:
                raise ValueError("Provider returned no assistant message")
            calls = message.pop("tool_calls", [])
            if calls and tools_enabled:
                tool_rounds += 1
                self._tool_rounds = tool_rounds
                # Retain calls/results for the provider, without retaining an
                # unverified tool preamble as if it were a completed action.
                self.conversation.append({**message, "content": "", "tool_calls": calls})
                waiting = False
                for call in calls:
                    tc = SimpleNamespace(id=call["id"], function=SimpleNamespace(**call["function"]))
                    command = _describe_tool_call(tc)
                    yield {"status": "tool", "command": command}
                    if waiting:
                        result = {"success": False, "error": "Not executed: confirmation or a newly loaded workflow requires a new decision."}
                    else:
                        result = await self._execute_tool(tc)
                    waiting = waiting or bool(result.get("awaiting_user_confirmation") or result.get("skill_loaded"))
                    issued = model_command(tc)
                    self.conversation.append(self._result_message(result, issued, role="tool", tool_call_id=tc.id))
                    yield {"status": "tool_done", "command": command, "success": result.get("success", False),
                           "awaiting_user_confirmation": bool(result.get("awaiting_user_confirmation"))}
                    if result.get("success") and not result.get("awaiting_user_confirmation"):
                        from lamb.aac.language import changed_test_assistant
                        changed = changed_test_assistant(issued)
                        if changed is not None:
                            # An open test tab for this assistant reloads its cases and runs.
                            yield {"status": "tests_changed", "assistant_id": changed}
                due = getattr(self, '_unguided_note_due', None)
                if due:
                    # After the whole round, so tool results stay next to their calls.
                    self.conversation.append({"role": "user", "content": "[System: Working without a guide]\n" + due})
                    self._unguided_note_due = None
                continue

            # A provider that ignores the no-tools request must not execute more work.
            text = message["content"]
            if not tools_enabled and not calls and not (text or '').strip():
                # Never end a budget-limited turn with only the notice (#521).
                from lamb.aac.language import budget_empty_answer
                reads = [t['command'] for t in self.tool_audit[-self.max_tool_rounds * 4:] if t.get('success') and t.get('phase') == 'completed']
                text = budget_empty_answer(self, reads)
            if tools_enabled and not calls and not self.pending_action and not listing_nudge:
                from lamb.aac.liteshell.commands import unread_listing_pages
                gaps = unread_listing_pages(getattr(self.shell, 'knowledge', None))
                if gaps:
                    # JAP PAG-04, round 5: after pages 1, 8 and 9 of 8 the model answered past the unread
                    # pages 2-7 in two of three runs. The held-back reply is dropped; the model answers again.
                    from lamb.aac.language import unread_listing_note
                    listing_nudge = True
                    self._followup_note = unread_listing_note(gaps)
                    continue
            if tools_enabled and not calls and not self.pending_action and not announced_nudge:
                from lamb.aac.language import announces_unfinished_work, ANNOUNCED_WORK_NOTE
                if announces_unfinished_work(text):
                    # The reply promised a step without taking it; ask once to act or say what blocks.
                    announced_nudge = True
                    # With tools enabled the reply is held back even when streaming; show it as usual.
                    yield text
                    yield "\n\n"
                    self.conversation.append({"role": "assistant", "content": text})
                    self._followup_note = ANNOUNCED_WORK_NOTE
                    continue
            if calls:
                if self.pending_action:
                    from lamb.aac.language import confirmation_fallback
                    text = confirmation_fallback(self)
                else:
                    text = "This turn reached its tool limit. No additional action was executed. Ask me to continue from the saved results."
                yield text
            elif not streaming or tools_enabled:
                yield text
            from lamb.aac.language import translation_confirmation, documentation_fallback_notice, unqueued_write_notice
            interpretation_notice = documentation_fallback_notice(self) + translation_confirmation(self)
            if not self.pending_action and self._shows_unqueued_write(text):
                interpretation_notice += unqueued_write_notice(self)
            if interpretation_notice:
                yield interpretation_notice
                text += interpretation_notice
            self.conversation.append({"role": "assistant", "content": text})
            if self.session_logger:
                self.session_logger.log_agent_response(text)
            return

    def _shows_unqueued_write(self, text):
        """True when the reply spells out a command that this session would queue for approval (#495)."""
        import re
        for candidate in re.findall(r'(?m)(?:^|`)[ \t]*((?:lamb|moodle)[ \t][^`\n]+)', text or ''):
            try:
                action_key, _, _, help_requested = prepare_command(candidate.strip(), getattr(self.shell, "allowlist", None))
            except (ValueError, TypeError):
                continue
            if not help_requested and self.authorizer.check(action_key) == 'ask':
                return True
        return False

    def _result_message(self, payload, command, *, role, tool_call_id=None, prefix='', suffix=''):
        from lamb.aac.result_store import encode
        message = {'role':role, 'content':prefix + json.dumps(payload, default=str, ensure_ascii=False).encode('utf-8', errors='backslashreplace').decode() + suffix}
        try: result_key = prepare_command(command)[0]
        except (ValueError, TypeError): result_key = 'unknown'
        message['_aac_result_command'] = result_key
        message['_aac_result_kind'] = ('workflow' if payload.get('skill_loaded') or payload.get('code') == 'workflow_required' else 'command')
        if tool_call_id is not None:
            message['tool_call_id'] = tool_call_id
        projector = getattr(self.shell, 'model_result', None)
        if callable(projector):
            from lamb.aac.result_store import RESULT_BYTES
            projected = projector(command, payload)
            reminder = self.activity_scope_note(result_key, payload)
            if reminder:
                # The note comes from the installed pack. Keep the actual tool result intact.
                candidate = {**projected, 'workflow_reminder': reminder}
                if len(encode(candidate)) <= RESULT_BYTES:
                    projected = candidate
            message['_aac_model_content'] = prefix + encode(projected).decode() + suffix
            if projected.get('context_result') and self.session_logger:
                try: key = prepare_command(command)[0]
                except (ValueError, TypeError): key = 'unknown'
                self.session_logger.log('context_result', {'command':key,
                    'original_bytes':projected['context_result']['original_bytes'],
                    'model_bytes':len(encode(projected)), 'stored':projected['context_result']['stored']})
        return message

    def unavailable_reason(self, key: str) -> str:
        """Say why an installed command is not offered to this user. A missing guide is never the reason."""
        if key.startswith('moodle.'):
            if 'moodle' not in ((self.skill_state or {}).get('integrations') or []):
                return ('Moodle is not connected for this account, or the organization has not enabled it. '
                        'The command was not executed. The user connects Moodle on the Moodle page.')
            return ("This Moodle operation is not enabled for this account by the organization's Moodle settings "
                    '(for example, writing is off), or this LAMB version does not have it. It was not executed.')
        return 'This command is outside your role; ask the appropriate administrator'

    async def _prepare_structured_plan(self, tool_call: Any) -> dict:
        """A plan given as fields. LAMB writes its commands, then it follows the path of every plan:
        the same validation, the same approval, the same execution (#568)."""
        from types import SimpleNamespace
        from lamb.aac.auto_work import PLAN_ATTEMPTS
        from lamb.aac.structured import plan_from_structure, rejection, command_for
        work = self.auto_work
        if work is None:
            return {"success": False, "executed": False, "error": "Plans are prepared inside a LEGATUS conversation."}
        if work.rejections >= PLAN_ATTEMPTS:
            return rejection([], attempt=work.rejections + 1, limit=PLAN_ATTEMPTS)
        try:
            plan, extend, problems = plan_from_structure(json.loads(tool_call.function.arguments))
        except (json.JSONDecodeError, TypeError):
            plan, extend, problems = None, False, [{"step": None, "field": "plan", "problem": "The tool arguments are not valid JSON."}]
        if not problems:
            call = SimpleNamespace(id=tool_call.id, function=SimpleNamespace(
                name="execute_command", arguments=json.dumps({"command": command_for(plan, extend)})))
            result = await self._execute_tool(call)
            if result.get("success") or result.get("awaiting_user_confirmation"):
                return result
            # The plan machinery names the step it refused as "Step ID: reason".
            match = re.fullmatch(r"Step ([a-z#][a-z0-9_]*): (.*)", result.get("error") or "", flags=re.S)
            problems = [{"step": match.group(1) if match else None, "field": "operation" if match else "plan",
                         "problem": match.group(2) if match else (result.get("error") or "Not accepted.")}]
        else:
            work.rejections += 1
        if self.session_logger:
            self.session_logger.log("plan_rejected", {"attempt": work.rejections, "problems": [
                {"step": p.get("step"), "field": p.get("field")} for p in problems]})
        return rejection(problems, attempt=work.rejections, limit=PLAN_ATTEMPTS)

    async def _test_subject(self, action_key, args, kwargs):
        """The name of the assistant a test command works on, for its approval card (#588). It is
        read with the teacher's own access and is not a command: nothing runs before the approval.
        No name is shown when it cannot be read."""
        from lamb.aac.approvals import assistant_argument
        import re
        assistant = assistant_argument(action_key, list(args or []), dict(kwargs or {}))
        reader = getattr(self.shell, 'assistant_name', None)
        if not assistant or len(str(assistant)) > 200 or reader is None:
            return None
        try:
            name = await reader(assistant)
        except Exception:
            return None
        if not isinstance(name, str) or not name.strip():
            return None
        # Stored names carry the owner's number in front ("133_stats_tutor"); teachers do not see it elsewhere.
        return {'assistant': re.sub(r'^\d+_', '', name.strip())[:200]}

    async def _execute_tool(self, tool_call: Any) -> dict:
        """Execute a tool call, checking authorization policy."""
        if tool_call.function.name == "prepare_plan":
            return await self._prepare_structured_plan(tool_call)
        if tool_call.function.name != "execute_command":
            return {"success": False, "error": "Unknown tool function"}
        try:
            fn_args = json.loads(tool_call.function.arguments)
        except (json.JSONDecodeError, TypeError):
            return {"success": False, "error": "Invalid JSON in tool arguments"}

        if not isinstance(fn_args, dict):
            return {"success": False, "error": "Tool arguments must be a JSON object"}
        command = fn_args.get("command", "")
        if not isinstance(command, str) or not command.strip():
            return {"success": False, "error": "No command provided"}

        # Reject unsupported/malformed commands before they can become pending writes.
        try:
            if self.auto_work:
                command = await self.auto_work.normalize(command)
            action_key, parsed_args, parsed_kwargs, help_requested = prepare_command(command, getattr(self.shell, "allowlist", None))
        except ValueError as error:
            result = ShellResult(False, error=unparsed_command_error(command, str(error)), command=command)
            if self.auto_work and result.error != str(error) and _parse_action_key(command) in ("plan.prepare", "plan.extend"):
                self.auto_work.rejections += 1  # a plan that could not be read counts as a rejected proposal
            self._record_audit(command, None, False, 0, result)
            if self.session_logger:
                self.session_logger.log_tool_call(command=command, success=False, elapsed_ms=0, error=result.error)
            return result.to_dict()
        allowed = getattr(self.shell, 'allowed_commands', None)
        if allowed is not None and action_key not in allowed:
            return {'success':False, 'error':self.unavailable_reason(action_key)}
        decision = await decide_policy(self, command, action_key, parsed_args, parsed_kwargs, help_requested)
        if isinstance(decision, dict):
            return decision
        refusal = skill_gate(self, command, action_key, parsed_args, parsed_kwargs, help_requested, decision.policy)
        if refusal is not None:
            return refusal

        # Self-referencing commands: inject current session_id
        if action_key == "session.rename" and self.session_id and "--session" not in command:
            command = f"{command} --session {self.session_id}"

        if decision.policy == "never":
            return {"success": False, "error": f"Action '{action_key}' is not allowed"}
        if decision.policy == "ask":
            return await queue_action(self, tool_call, command, action_key, parsed_args, parsed_kwargs, decision)
        # policy == "auto" — execute directly
        result = await execute_action(self, command, action_key, decision.covered)
        from lamb.aac.skill_routing import unguided_turn_note
        unguided_turn_note(self, action_key, help_requested, result)
        return result

    async def _resolve_pending_action(self, user_message: str, events=None) -> str | None:
        """Check if user approved/rejected the pending action.

        Returns a string (can be empty) if the action was resolved,
        None if the message is unrelated to the pending action.
        """
        action = self.pending_action
        # Older sessions may already contain an unsupported proposal. Recover on
        # the next message without executing it or requiring meaningless approval.
        try:
            prepare_command(action["command"], getattr(self.shell, "allowlist", None))
        except ValueError as error:
            self.pending_action = None
            self.note_unguided(action.get('unguided'), 'failed')
            result = ShellResult(False, error=str(error), command=action["command"])
            self._record_audit(action["command"], action.get("action_key"), False, 0, result)
            self.conversation.append({"role": "user", "content": f"[System: Removed invalid pending action; nothing executed. {error}]"})
            return None
        classification = self.approval_decision or classify_user_confirmation(
            user_message, action.get("action_key") or self.authorizer.resolve_action_key(action["command"]) or ""
        )
        self.approval_decision = None
        if classification in {'reject', 'edit'} and action.get('moodle_review') and getattr(self.shell, 'moodle', None):
            from lamb.moodle.imports import discard_preparation
            try:
                await anyio.to_thread.run_sync(discard_preparation, self.shell.moodle, action['moodle_review'])
            except (OSError, ValueError, PermissionError, KeyError, TypeError):
                # Refusing an action must succeed even when its store is busy.
                # Unused preparations still expire; attempted work stays pinned.
                logger.warning('Unused Moodle preparation retained for scheduled cleanup')
        if classification == 'edit':
            self.pending_action = None
            self.note_unguided(action.get('unguided'), 'cancelled')
            self.conversation.append({'role': 'user', 'content':
                '[System: The user is revising the proposal. Nothing was executed. Prepare a new action with their changes; do not ask for a preliminary approval.]'})
            return None

        if classification == "approve":
            # Execute the queued command
            self.pending_action = None
            try:
                if action.get('plan') and self.auto_work:
                    self.auto_work.approve(action['plan'])
                    result = ShellResult(True, data={'plan_id': action['plan']['id'], 'next': 'Run lamb plan execute now, then analyze, evaluate, save report and finish without further permission.'})
                elif self.auto_work:
                    if action.get('call_limit'):
                        self.auto_work.task['call_limit'] = max(action['call_limit'], self.auto_work.task['call_limit'])
                        self.auto_work.save()
                    result = await self.auto_work.execute(action['command'], confirmed=True, review=action.get('moodle_review'), batch_snapshot=action.get('batch_snapshot'))
                elif action.get("action_key") == "moodle.assign.grade" or action.get("moodle_review") is not None:
                    result = await self.shell.execute(action["command"], confirmed=True, review=action.get('moodle_review'))
                elif (action.get("action_key") or "").startswith("moodle."):
                    result = await self.shell.execute(action["command"], confirmed=True)
                else:
                    result = await self.shell.execute(action["command"])
            except Exception as error:
                result = ShellResult(False, error=str(error), command=action['command'])
            except BaseException:
                self.note_unguided(action.get('unguided'), 'interrupted')
                self._record_interrupted(action["command"], action.get("action_key"))
                self.conversation.append({"role": "user", "content": user_message})
                self.conversation.append({"role": "user", "content":
                    "[System: Approved action interrupted. Outcome may be unknown. Read back state before retrying: " + action['command'] + "]"})
                raise
            partial = isinstance(result.data, dict) and result.data.get('status') == 'partial'
            self.note_unguided(action.get('unguided'), 'succeeded' if result.success and not partial else 'failed')
            adopt_created(self, action.get("action_key"), result)
            self._record_audit(action["command"], action.get("action_key"), result.success, result.elapsed_ms, result)

            if self.session_logger:
                self.session_logger.log_user_message(user_message)
                self.session_logger.log_tool_call(
                    command=action["command"],
                    success=result.success,
                    elapsed_ms=result.elapsed_ms,
                    data=result.data,
                    error=result.error,
                )

            if events is not None and result.success and not result.to_dict().get('awaiting_user_confirmation'):
                from lamb.aac.language import changed_test_assistant
                changed = changed_test_assistant(action['command'])
                if changed is not None:
                    events.append({'status': 'tests_changed', 'assistant_id': changed})

            # Inject into conversation: user message + system result
            self.conversation.append({"role": "user", "content": user_message})
            self.conversation.append(self._result_message(result.to_dict(), action['command'], role='user',
                prefix='[System: User approved. Action executed. Result: ', suffix=']'))
            return ""

        elif classification == "reject":
            self.pending_action = None
            self.note_unguided(action.get('unguided'), 'rejected')

            if self.session_logger:
                self.session_logger.log_user_message(user_message)
                self.session_logger.log("action_rejected", {"command": action["command"]})

            self.conversation.append({"role": "user", "content": user_message})
            self.conversation.append({
                "role": "user",
                "content": "[System: User declined the action. It was not executed.]",
            })
            return ""

        else:
            # Ambiguous message — treat as a new message, keep pending action
            # The agent will respond to whatever the user said, and the
            # pending action remains for the next turn
            self._pending_undecided = True
            return None

    def _record_interrupted(self, command, action_key):
        result = ShellResult(False, error='Interrupted; outcome unknown. Read back state before retrying.', command=command)
        self._record_audit(command, action_key, False, 0, result)
        self.tool_audit[-1]['outcome'] = 'unknown'
        self.tool_audit[-1]['phase'] = 'interrupted'
        self.tool_audit[-1]['interrupted'] = True

    def _record_audit(
        self, command: str, action_key: str | None,
        success: bool, elapsed_ms: float, result: Any,
        queued: bool = False,
    ) -> None:
        """Record a structured tool use event."""
        from datetime import datetime
        intent = _TOOL_LABELS.get(action_key or "", command[:50])
        if "--bypass" in command or "--debug" in command:
            intent += " (pipeline debug)"
        if queued:
            intent += " [awaiting confirmation]"

        event = {
            "ts": datetime.utcnow().isoformat() + "Z",
            "command": command,
            "action_key": action_key or "",
            "intent": intent,
            "success": success,
            "phase": "awaiting_confirmation" if queued else "completed" if success else "failed",
            "elapsed_ms": round(elapsed_ms, 1),
            "artifacts": _extract_artifacts(command, result),
            "summary": _summarize_result(action_key or "", result),
        }
        self.tool_audit.append(event)

    def reset(self) -> None:
        if self.pending_action:
            self.note_unguided(self.pending_action.get('unguided'), 'cancelled')
        self.conversation.clear()
        if self.skill_state is not None:
            self.skill_state.pop("interrupted_tool_indexes", None)
        self.pending_action = None
        self.tool_audit.clear()

    def get_stats(self) -> dict:
        tool_calls = len(self.shell.history)
        total_time = sum(r.elapsed_ms for r in self.shell.history)
        errors = sum(1 for r in self.shell.history if not r.success)
        return {
            "turns": len([m for m in self.conversation if m["role"] == "user"]),
            "tool_calls": tool_calls,
            "tool_errors": errors,
            "total_tool_time_ms": round(total_time, 1),
            "model": self.model,
        }
