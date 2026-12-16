"""Shared administration contract for the two Creator assistant-defaults routes."""
from fastapi import HTTPException, Request

from lamb.auth_context import AuthContext
from creator_interface.request_data import read_object

_TEXT_SETTINGS = (
    "connector", "llm", "rag_processor", "prompt_processor", "prompt_template",
    "system_prompt", "surfer_system_prompt", "surfer_prompt_template",
)


def require_defaults_admin(auth: AuthContext, slug: str) -> None:
    auth.require_org_admin()
    if not auth.is_system_admin and auth.organization.get("slug") != slug:
        raise HTTPException(403, "You can manage defaults only for your own organization.")


async def read_defaults(request: Request, *, wrapped: bool = False) -> dict:
    """Check fields the assistant form consumes, preserving plugin-specific extensions."""
    body = await read_object(request)
    if wrapped:
        body = body.get("assistant_defaults", body)
    if not isinstance(body, dict):
        raise HTTPException(400, "Assistant defaults must be a JSON object.")
    for name in _TEXT_SETTINGS:
        if name in body and body[name] is not None and not isinstance(body[name], str):
            raise HTTPException(400, f"Use text for the assistant default '{name}'.")
    placeholders = body.get("rag_placeholders", [])
    if not isinstance(placeholders, list) or not all(isinstance(p, str) for p in placeholders):
        raise HTTPException(400, "Use a list of text values for rag_placeholders.")
    return body
