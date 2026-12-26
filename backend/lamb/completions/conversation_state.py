"""Completion-owned system prompts with durable and caller-held context adapters."""
import json
from dataclasses import dataclass
from fastapi import HTTPException
from .fixed_document import chosen, with_document
from .prompt_filters import run_filters, validated_items


@dataclass(frozen=True)
class Conversation:
    source: str
    id: str
    owner: str


def migrate(cursor, prefix=""):
    table = f"{prefix}prompt_filter_states"
    chats = f"{prefix}lamb_chats"
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {table} (
        chat_id TEXT NOT NULL, assistant_id INTEGER NOT NULL,
        owner TEXT NOT NULL, organization_id INTEGER NOT NULL,
        system_prompt TEXT NOT NULL, definition TEXT NOT NULL,
        PRIMARY KEY (chat_id, assistant_id))""")
    cursor.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_delete
        AFTER DELETE ON {chats} BEGIN
        DELETE FROM {table} WHERE chat_id = OLD.id; END""")

def _chat(cursor, prefix, context, chat_id, assistant_id):
    # "core": a conversation of the one store, owned by the key it was made with (lamb.conversations).
    # "creator": a Creator user's own chat.
    if context.source == "core":
        table, owner = f"{prefix}conversations", "key_id"
    else:
        table, owner = f"{prefix}lamb_chats", "user_id"
    row = cursor.execute(f"SELECT chat FROM {table} WHERE id=? AND {owner}=? AND assistant_id=?",
                         (chat_id, context.owner, assistant_id)).fetchone()
    if not row:
        raise HTTPException(404, "Conversation unavailable")
    return json.loads(row[0])


def resolve(connection, prefix, context, assistant, config, request):
    """Check ownership and atomically read/initialize before any provider call."""
    table = f"{prefix}conversation_prompts" if context.source == "core" else f"{prefix}prompt_filter_states"
    org = assistant.organization_id
    if org is None:
        raise HTTPException(400, "The assistant must belong to an organization.")
    try:
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.cursor()
        chat = _chat(cursor, prefix, context, context.id, assistant.id)
        row = cursor.execute(f"SELECT system_prompt, owner, organization_id, definition FROM {table} "
                             "WHERE chat_id = ? AND assistant_id = ?", (context.id, assistant.id)).fetchone()
        if row and row[1:3] != (context.owner, org):
            raise HTTPException(404, "Conversation scenario not found.")
        if row and row[3] != "null":
            result = row[0]
            # The document of the first turn, or none, whatever the teacher chose later (#663).
            document = chosen(row[3])
            if document != chosen(config):
                assistant = with_document(assistant, document)
        else:
            history = chat.get("history", {}).get("messages", {})
            continuing = bool(row) or has_prior_answer(history.values()) or has_prior_answer(request.get("messages", []))
            items = validated_items(config, assistant.system_prompt)
            if continuing and any(item["enabled"] for item in items):
                raise HTTPException(409, "This conversation has no retained system prompt. Start a new conversation.")
            assigned = []
            result = run_filters(assistant.system_prompt or "", items, owner=getattr(assistant, "owner", None),
                                 org=org, cursor=cursor, prefix=prefix, assigned=assigned)
            # Only the completed draw can create an assignment. Store its label
            # beside the frozen prompt so page edits never rewrite past draws.
            definition = json.dumps({"version": 1, "items": items, **({"assigned_pages": assigned} if assigned else {}),
                                     **({"fixed_document": chosen(config)} if chosen(config) else {})})
            if row:
                cursor.execute(f"UPDATE {table} SET system_prompt=?, definition=? WHERE chat_id=? AND assistant_id=?",
                               (result, definition, context.id, assistant.id))
            else:
                cursor.execute(f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?)",
                               (context.id, assistant.id, context.owner, org, result, definition))
        connection.commit()
        return assistant.model_copy(update={"system_prompt": result})
    except Exception:
        connection.rollback()
        raise


def has_prior_answer(messages):
    return any(m.get("role") == "assistant" and m.get("content") for m in messages)


@dataclass
class PromptContext:
    """Caller-owned ephemeral context. It grants no authentication or permissions."""
    system_prompt: str | None = None
    assistant_id: int | None = None
    organization_id: int | None = None

    @classmethod
    def from_payload(cls, payload):
        if (not isinstance(payload, dict) or set(payload) != {
                "version", "system_prompt", "assistant_id", "organization_id"}
                or type(payload["version"]) is not int or payload["version"] != 1
                or not isinstance(payload["system_prompt"], str)
                or len(payload["system_prompt"]) > 100_000
                or type(payload["assistant_id"]) is not int
                or type(payload["organization_id"]) is not int):
            raise HTTPException(400, "Invalid prompt_context. Use the context returned by this assistant.")
        return cls(payload["system_prompt"], payload["assistant_id"], payload["organization_id"])

    def export(self):
        return {"version": 1, "assistant_id": self.assistant_id,
                "organization_id": self.organization_id, "system_prompt": self.system_prompt}

    def prepare(self, assistant, config):
        if self.system_prompt is None:
            self.system_prompt = run_filters(assistant.system_prompt or "",
                                             validated_items(config, assistant.system_prompt),
                                             owner=getattr(assistant, "owner", None), org=assistant.organization_id)
            self.assistant_id, self.organization_id = assistant.id, assistant.organization_id
        elif (self.assistant_id, self.organization_id) != (assistant.id, assistant.organization_id):
            raise HTTPException(409, "Prompt context belongs to a different assistant or organization.")
        return assistant.model_copy(update={"system_prompt": self.system_prompt})


def prepare_assistant(assistant, config, request, context=None, *, prompt_context=None):
    # Input roles are not authority. Trusted API adapters pass authoritative base
    # instructions through PromptContext; plugins may add dynamic system content.
    if any(m.get("role") in {"system", "developer"} for m in request.get("messages", [])):
        raise HTTPException(400, "Pass authorized base instructions through prompt_context, not conversation messages.")
    if context is None:
        if prompt_context is None and has_prior_answer(request.get("messages", [])):
            raise HTTPException(409, "Continuation requires initialized prompt context or a saved conversation.")
        return (prompt_context or PromptContext()).prepare(assistant, config)
    if prompt_context is not None:
        raise HTTPException(400, "Do not combine prompt_context with a saved conversation.")
    if context.source not in ("creator", "core"):
        raise HTTPException(400, "Unsupported conversation source")
    from lamb.database_manager import LambDatabaseManager
    manager = LambDatabaseManager()
    prefix = manager.table_prefix
    connection = manager.get_connection()
    if connection is None:
        raise HTTPException(503, "Conversation state storage is unavailable.")
    try:
        return resolve(connection, prefix, context, assistant, config, request)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Could not persist the conversation system prompt. Please retry.") from exc
    finally:
        connection.close()
