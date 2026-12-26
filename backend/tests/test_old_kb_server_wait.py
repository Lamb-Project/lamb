"""A slow old KB Server delays the chat that asks it, and no other."""
import asyncio
import threading
from types import SimpleNamespace

import pytest

from lamb.completions import main, small_fast_model_helper as fast
from lamb.completions.rag import context_aware_rag, hierarchical_rag, simple_rag
from tests.test_prompt_filters import assistant


@pytest.mark.parametrize("module", [simple_rag, context_aware_rag, hierarchical_rag])
def test_other_chats_go_on_while_one_waits(monkeypatch, module):
    waiting, answer = threading.Event(), threading.Event()

    def slow(url, headers, json, timeout):
        waiting.set()
        assert answer.wait(5), "The other chat could not go on"
        return SimpleNamespace(status_code=200, json=lambda: {"results": [
            {"data": "The wheel turns.", "similarity": 0.9, "metadata": {"filename": "mill.md"}}]})

    monkeypatch.setattr(module.requests, "post", slow)
    monkeypatch.setattr(fast, "is_small_fast_model_configured", lambda owner: False)
    monkeypatch.setattr(module, "OrganizationConfigResolver", lambda owner: SimpleNamespace(
        get_knowledge_base_config=lambda: {"server_url": "http://old.invalid", "api_token": "fixture"}))

    async def two_chats():
        question = {"messages": [{"role": "user", "content": "What turns?"}]}
        first = asyncio.create_task(main.get_rag_context(
            question, {"old": module.rag_processor}, "old", assistant(name="Mill", owner="ana@example.invalid", RAG_collections="7")))
        while not (waiting.is_set() or first.done()):
            await asyncio.sleep(0.01)
        answer.set()  # Only a free event loop reaches this line.
        return await first

    assert "The wheel turns." in asyncio.run(two_chats())["context"]
