"""Saved or explicit prompt context for authenticated external API clients."""
from fastapi import HTTPException
from .conversation_state import PromptContext


def facade_prompt_context(body, assistant_id, conversation):
    """For already-authorized API callers only; never an end-user identity source.

    Every caller holds a key that names the assistants it may use; the runner checks it.
    """
    requested = body.get("return_prompt_context", False)
    if type(requested) is not bool:
        raise HTTPException(400, "return_prompt_context must be a boolean.")
    payload = body.get("prompt_context")
    if conversation is not None:
        if payload is not None or requested:
            raise HTTPException(400, "Do not combine prompt_context with a saved conversation.")
        return None, False, body["messages"]
    context = PromptContext.from_payload(payload) if payload is not None else None
    messages = body["messages"]
    # Preserve the standard full-context API pattern for authorized backends.
    # A leading system message is already initialized, so it is not filtered.
    if messages and messages[0].get("role") == "system":
        if context is not None:
            raise HTTPException(400, "Supply either prompt_context or a leading system message.")
        from .main import get_assistant_details
        selected = get_assistant_details(assistant_id)
        context = PromptContext.from_payload({"version": 1, "assistant_id": int(assistant_id),
            "organization_id": selected.organization_id, "system_prompt": messages[0].get("content")})
        messages = messages[1:]
    return context, requested, messages
