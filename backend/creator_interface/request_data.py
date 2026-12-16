"""Input helpers for Creator routes with dynamic, extensible JSON documents."""
import json
from typing import NoReturn

from fastapi import HTTPException, Request


def invalid(field: str, message: str) -> NoReturn:
    """Keep the text detail older clients use and identify the field to API clients."""
    raise HTTPException(400, message, headers={"X-Lamb-Error": "invalid_input", "X-Lamb-Field": field})


async def read_object(request: Request, *, optional: bool = False) -> dict:
    if optional and isinstance(request, Request) and not await request.body():
        return {}
    try:
        body = await request.json()
        # The value must survive the DB and a JSON response, including plugin settings.
        json.dumps(body, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError):
        invalid("body", "Provide valid JSON in the request body.")
    if not isinstance(body, dict):
        invalid("body", "The request body must be a JSON object.")
    return dict(body)


def text_fields(body: dict, *names: str) -> None:
    for name in names:
        if name in body and not isinstance(body[name], str):
            invalid(name, f"Use text for '{name}'.")


async def assistant_input(request: Request) -> dict:
    """Resolve legacy spellings before merging with stored fields on a partial edit."""
    body = await read_object(request)
    if "metadata" not in body and "api_callback" in body:
        body["metadata"] = body["api_callback"]
    if "system_prompt" not in body and "instructions" in body:
        body["system_prompt"] = body["instructions"]
    if "name" in body and (not isinstance(body["name"], str) or not body["name"].strip()):
        invalid("name", "Assistant name is required and must be text.")
    for name in ("description", "prompt_template", "system_prompt", "RAG_collections"):
        if name in body and body[name] is None:
            body[name] = ""
    text_fields(body, "description", "prompt_template", "system_prompt")
    if "RAG_collections" in body and not isinstance(body["RAG_collections"], str):
        invalid("RAG_collections", "Use a comma-separated list of knowledge base IDs or names.")
    if "metadata" in body:
        meta = body["metadata"]
        if meta is None or (isinstance(meta, str) and not meta.strip()):
            meta = {}
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
                json.dumps(meta, allow_nan=False, ensure_ascii=False).encode("utf-8")
            except (ValueError, RecursionError):
                invalid("metadata", "Assistant metadata must contain valid JSON.")
        if not isinstance(meta, dict):
            invalid("metadata", "Assistant metadata must be a JSON object.")
        for key in ("connector", "llm", "prompt_processor", "rag_processor"):
            if key in meta and meta[key] is not None and not isinstance(meta[key], str):
                invalid("metadata." + key, f"Use text for the assistant setting '{key}'.")
        # The database-facing Assistant model stores its metadata as JSON text.
        body["metadata"] = json.dumps(meta)
        body.pop("api_callback", None)
    return body



def positive_id(value, field: str) -> int:
    """Accept integer IDs and decimal strings from HTML selections."""
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        value = int(value)
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        invalid(field, f"Use a positive integer ID for {field}.")
    return value


async def bulk_user_ids(request: Request) -> list[int]:
    body = await read_object(request)
    ids = body.get("user_ids", [])
    if not isinstance(ids, list):
        invalid("user_ids", "Provide a list of user IDs.")
    return list(dict.fromkeys(positive_id(uid, "user_ids") for uid in ids))
