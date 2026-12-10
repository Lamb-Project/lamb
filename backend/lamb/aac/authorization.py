"""AAC action authorization.

Determines whether a liteshell command should execute immediately (auto),
require user confirmation (ask), or be blocked (never).

Confirmation is handled at the Python level, not by the LLM. When a command
needs confirmation, the agent loop returns a description and the next user
message is classified as approval/rejection before the action executes.
"""

from __future__ import annotations


from lamb.logging_config import get_logger

logger = get_logger(__name__, component="AAC")

# Role layer a command needs. This is LAMB's policy (issue #567): a knowledge pack carries
# guidance, never permission. A command not listed here is offered to every creator; its
# endpoint still checks ownership and role, and writes still pass the confirmation below.
COMMAND_LAYERS: dict[str, str] = {}


def allowed_commands(layers) -> set[str]:
    """Installed commands offered to a user holding these role layers."""
    from lamb.aac.liteshell.shell import COMMAND_CONTRACTS
    return {key for key in COMMAND_CONTRACTS
            if (bool({'admin', 'org_admin'} & set(layers)) if key.startswith('admin.')
                else COMMAND_LAYERS.get(key, 'creator') in layers)}


# Default policy: which commands need confirmation
DEFAULT_POLICY: dict[str, str] = {
    'admin.menu': 'auto', 'admin.mode': 'auto', 'admin.status': 'auto',
    'admin.read': 'auto', 'admin.form': 'auto', 'admin.change': 'auto',
    'admin.propose': 'ask',
    'plan.prepare': 'ask', 'plan.execute': 'auto', 'plan.status': 'auto', 'plan.finish': 'auto',
    'plan.allow-calls': 'ask', 'report.save': 'ask', 'report.get': 'auto',
    'plan.cancel': 'auto', 'plan.reconcile': 'auto',
    'plan.extend': 'ask',
    'change.list': 'auto', 'change.get': 'auto', 'change.restore': 'ask',
    'document.list': "auto",
    'document.open': "auto",
    'document.read': "auto",
    'notebook.list': "auto",
    'notebook.read': "auto",
    'notebook.write': "auto",

    "result.read": "auto",
    "learning-scenario.list": "auto",
    "learning-scenario.get": "auto",
    "learning-scenario.create": "ask",
    "learning-scenario.update": "ask",
    "learning-scenario.remove": "ask",
    "learning-scenario.duplicate": "ask",
    "learning-scenario.default": "ask",
    "learning-scenario.selected": "auto",
    "learning-scenario.select": "ask",

    'whoami': 'auto',
    'glossary': 'auto',
    'translate': 'auto',
    'assistant.export': 'auto',
    'kb.list-shared': 'auto',
    'kb.plugins': 'auto',
    'kb.query-plugins': 'auto',
    'kb.update': 'ask',
    'kb.delete': 'ask',
    'kb.delete-file': 'ask',
    'kb.share': 'ask',
    'kb.ingest': 'ask',
    'job.get': 'auto',
    'job.retry': 'ask',
    'job.cancel': 'ask',
    'rubric.delete': 'ask',
    'rubric.duplicate': 'ask',
    'rubric.share': 'ask',
    'rubric.generate': 'auto',
    'template.list-shared': 'auto',
    'template.create': 'ask',
    'template.update': 'ask',
    'template.delete': 'ask',
    'template.duplicate': 'ask',
    'template.share': 'ask',
    'template.export': 'auto',
    'test.cases': 'auto',
    'test.case-detail': 'auto',
    'test.delete-case': 'ask',
    'test.scenario-detail': 'auto',
    'test.delete-scenario': 'ask',

    "frontend-manage.current": "auto", "frontend-manage.open": "auto",
    "kb.jobs": "auto", "kb.status": "auto",
    "kb.create": "ask", "kb.query": "auto",
    "rubric.create": "ask", "rubric.update": "ask", "test.evaluations": "auto",
    "analytics.analysis-context": "auto",
    "analytics.reports": "auto",
    "analytics.report": "auto",
    "analytics.chats": "auto",
    "analytics.chat-detail": "auto",
    "analytics.stats": "auto",
    "analytics.timeline": "auto",
    # Reads — always auto
    "assistant.list": "auto",
    "assistant.list-shared": "auto",
    "assistant.get": "auto",
    "assistant.config": "auto",
    "rubric.list": "auto",
    "rubric.list-public": "auto",
    "rubric.get": "auto",
    "rubric.export": "auto",
    "kb.list": "auto",
    "kb.get": "auto",
    "template.list": "auto",
    "template.get": "auto",
    "assistant.list-published": "auto",
    "help": "auto",
    # Skill commands — auto (read-only, no side effects)
    "skill.list": "auto",
    "skill.load": "auto",
    # Session self-rename — auto (cosmetic, scoped to current session)
    "session.rename": "auto",
    # Documentation commands — auto (read-only)
    "docs.index": "auto",
    "docs.read": "auto",
    # Chat — auto (user explicitly requests it, uses tokens but that's expected)
    "assistant.chat": "auto",
    # Test resources: reads are automatic; saved cases, runs and judgments need approval.
    "test.scenarios": "auto",
    "test.add": "ask",
    "test.update": "ask",
    "test.run": "ask",
    "test.runs": "auto",
    "test.run-detail": "auto",
    "test.evaluate": "ask",
    # Debug — auto (read-only, zero tokens for bypass)
    "assistant.debug": "auto",
    "assistant.preview-filters": "auto",
    # Writes — ask by default
    "assistant.create": "ask",
    "assistant.update": "ask",
    "assistant.publish": "ask",
    "assistant.unpublish": "ask",
    "assistant.delete": "ask",
}

# Words/phrases that indicate approval across supported languages (en, es, ca, eu)
_APPROVAL_WORDS = {
    "yes", "y", "yeah", "yep", "yup", "sure", "ok", "okay", "proceed", "confirm",
    "confirmed", "approve", "approved", "absolutely", "affirmative", "right",
    "go", "do",
    "sí", "si", "s", "vale", "claro", "confirmo", "confirmado",
    "endavant", "confirma", "confirmat",
    "bai", "b", "konfirmatu",
}

_APPROVAL_PHRASES = {
    "go ahead", "do it", "go for it", "sounds good", "that works",
    "yes please", "yes do it", "ok go ahead", "yeah sure",
    "por supuesto", "de acuerdo", "hazlo", "adelante", "dale",
    "sí que sí", "está bien", "me parece bien",
    "fes-ho", "d'acord", "tira endavant", "molt bé",
    "aurrera", "egin", "ados",
}

_REJECTION_WORDS = {
    "not", "no", "n", "nope", "nah", "cancel", "stop", "abort", "reject", "rejected",
    "don't", "dont", "negative", "wait",
    "cancela", "para", "detente",
    "cancel·la", "atura",
    "e", "ez", "utzi", "gelditu",
}

_REJECTION_PHRASES = {
    "no thanks", "not now", "hold on", "never mind", "forget it",
    "clear", "clear it", "clear pending action", "clear the pending action",
    "no gracias", "ahora no", "déjalo", "olvídalo",
    "no gràcies", "ara no", "deixa-ho",
}


class ActionAuthorizer:
    """Check authorization policy for liteshell commands."""

    def __init__(self, policy: dict[str, str] | None = None):
        self.policy = policy or DEFAULT_POLICY.copy()

    def check(self, action_key: str) -> str:
        """Return 'auto', 'ask', or 'never' for the given action.

        Unknown actions default to 'ask' (safe default).
        """
        if action_key.startswith('moodle.'):
            from lamb.moodle.contract import command_specs
            key=action_key.removeprefix('moodle.')
            from lamb.moodle.document_contract import document_specs
            if key in document_specs(): return document_specs()[key].policy
            from lamb.moodle.task_contract import task_specs
            if key in task_specs(): return 'auto'
            if key in {'sync','cache.show'}: return 'auto'
            if key=='import.file': return 'ask'
            spec=command_specs().get(key)
            return spec.policy if spec else 'never'
        return self.policy.get(action_key, "ask")

    def resolve_action_key(self, command_str: str) -> str | None:
        """Extract the action key (e.g., 'assistant.create') from a command string."""
        tokens = command_str.strip().split()
        if tokens and tokens[0] == "lamb":
            tokens = tokens[1:]
        if not tokens:
            return None
        if len(tokens) >= 2 and not tokens[1].startswith("-"):
            return f"{tokens[0]}.{tokens[1]}"
        return tokens[0]


def classify_user_confirmation(message: str) -> str:
    """Classify a user message as 'approve', 'reject', or 'other'.

    Strategy: normalize the message, then check against known approval/rejection
    words and phrases. Short messages (< 8 words) that contain approval/rejection
    signals are classified. Longer messages are treated as 'other' since the user
    is probably saying something more nuanced.
    """
    text = message.strip().rstrip("!.,;:").lower()
    words = [word.strip("!.,;:?") for word in text.split()]

    # Empty
    if not words:
        return "other"

    # Long messages are probably not simple yes/no
    if len(words) > 8:
        return "other"

    # Contradictory short replies must never approve a pending write.
    approval_signals = [w for i,w in enumerate(words) if w in _APPROVAL_WORDS
                        and not (w == "do" and i + 1 < len(words) and words[i + 1] == "not")]
    if approval_signals and any(w in _REJECTION_WORDS for w in words):
        return "other"

    if words[:2] == ["do", "not"]:
        return "reject"

    # Check exact phrase match first
    if text in _APPROVAL_PHRASES:
        return "approve"
    if text in _REJECTION_PHRASES:
        return "reject"

    # Check if first word is a strong signal
    first = words[0]
    if first in approval_signals:
        return "approve"
    if first in _REJECTION_WORDS:
        return "reject"

    # Check if any word is a strong approval/rejection signal (for short messages)
    if len(words) <= 4:
        for w in words:
            if w in approval_signals:
                return "approve"
        for w in words:
            if w in _REJECTION_WORDS:
                return "reject"

    return "other"
