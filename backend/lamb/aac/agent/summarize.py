"""One-line summaries of tool call results, for the AAC audit trail.

summarize_result(action_key, result) turns a LiteShell result into the short
text stored as the audit entry's "summary". Each action key with a special
format has a small handler in _HANDLERS; every other key, and any handler
that raises, falls back to listing the first dict keys.

Moved out of lamb.aac.agent.loop (#600); loop.py re-exports it as
_summarize_result.
"""

from __future__ import annotations

from typing import Any, Callable


def _assistant_get(d: dict) -> str:
    return f"name={d.get('name','?')}, llm={d.get('llm','?')}, rag={d.get('rag_processor','none')}"


def _assistant_create(d: dict) -> str:
    return f"created id={d.get('assistant_id','?')}, name={d.get('name','?')}"


def _assistant_update(d: dict) -> str:
    return f"updated {', '.join(d.get('updated_fields', []))}" if 'updated_fields' in d else "updated"


def _assistant_publish(d: dict) -> str:
    return f"assistant {d.get('id', '?')}: published={d.get('published')}"


def _assistant_delete(d: dict) -> str:
    return d.get("message", "deleted")


def _assistant_config(d: dict) -> str:
    caps = d.get("capabilities", d)
    connectors = caps.get("connectors", {})
    models = sum(len(v) if isinstance(v, list) else 0 for v in connectors.values())
    return f"{len(connectors)} connectors, {models} models"


def _assistant_debug(d: dict) -> str:
    resp = d.get("response", "")
    return f"context: {len(resp)} chars" if resp else "empty response"


def _rubric_get(d: dict) -> str:
    rd = d.get("rubric_data", {})
    criteria = rd.get("criteria", [])
    return f"title={d.get('title','?')}, {len(criteria)} criteria"


def _test_run(d: dict) -> str:
    tok = d.get("token_usage", {}).get("total_tokens", 0)
    return f"tokens={tok}, {d.get('elapsed_ms',0):.0f}ms" if tok else f"{d.get('elapsed_ms',0):.0f}ms"


def _empty(d: dict) -> str:
    # test.scenarios / test.cases / model.list / kb.list: their list form is
    # summarized before dispatch, so a dict here summarizes to nothing.
    return ""


def _test_add(d: dict) -> str:
    return f"title={d.get('title', '?')}"


def _test_evaluate(d: dict) -> str:
    return f"verdict={d.get('verdict', '?')}"


def _kb_get(d: dict) -> str:
    files = d.get("files", [])
    if "documents" in d:
        ready = sum(row.get("status") == "ready" for row in d["documents"])
        return f"name={d.get('name','?')}, {ready} of {len(d['documents'])} documents ready"
    return f"name={d.get('name','?')}, {len(files)} files"


def _analytics_chats(d: dict) -> str:
    # The page position, not just the row count, so the audit shows whether the listing reached its end.
    page, pages, total = ('?' if d.get(k) is None else d[k] for k in ('page', 'total_pages', 'total'))
    return f"page {page}/{pages}, {len(d['chats'])} of {total} chats"


_HANDLERS: dict[str, Callable[[dict], str]] = {
    "assistant.get": _assistant_get,
    "assistant.create": _assistant_create,
    "assistant.update": _assistant_update,
    "assistant.publish": _assistant_publish,
    "assistant.unpublish": _assistant_publish,
    "assistant.delete": _assistant_delete,
    "assistant.config": _assistant_config,
    "assistant.debug": _assistant_debug,
    "rubric.get": _rubric_get,
    "test.run": _test_run,
    "test.scenarios": _empty,
    "test.cases": _empty,
    "test.add": _test_add,
    "test.evaluate": _test_evaluate,
    "model.list": _empty,
    "kb.list": _empty,
    "kb.get": _kb_get,
    "kb.documents": _kb_get,
    "analytics.chats": _analytics_chats,
}


def summarize_result(action_key: str, result: Any) -> str:
    """Generate a one-line summary of a tool call result."""
    if result is None:
        return ""
    if hasattr(result, "error") and result.error:
        return f"error: {result.error[:80]}"
    if not hasattr(result, "data") or result.data is None:
        return ""

    d = result.data
    if not isinstance(d, dict):
        # List data is summarized as "N items" here, before dispatch, for
        # every action key (so no handler ever sees a list).
        if isinstance(d, list):
            return f"{len(d)} items"
        return str(d)[:80]

    try:
        handler = _HANDLERS.get(action_key)
        if handler is not None:
            return handler(d)
    except Exception:
        pass

    # Fallback: show key count or first key
    if isinstance(d, dict):
        keys = list(d.keys())[:3]
        return f"keys: {', '.join(keys)}"
    return ""
