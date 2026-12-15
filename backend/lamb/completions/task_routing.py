"""Keep assistant runs on the same chat path in both response modes."""

from fastapi import HTTPException

from utils.langsmith_config import add_trace_metadata, is_tracing_enabled


def require_chat_request(request: dict) -> None:
    """The assistant runner accepts chat. Metadata cannot select a different model."""
    metadata = request.get("metadata", {})
    if not isinstance(metadata, dict):
        raise HTTPException(400, "metadata must be an object")
    if "task" in metadata:
        raise HTTPException(400, "metadata.task is unsupported for assistant completions")
    if is_tracing_enabled():
        add_trace_metadata("request_kind", "chat")
