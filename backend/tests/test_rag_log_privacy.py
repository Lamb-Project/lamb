"""Retrieval outputs stay available to the completion pipeline without entering diagnostics."""
import io
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from lamb.completions import small_fast_model_helper as fast
from lamb.completions.rag import context_aware_rag, hierarchical_rag, simple_rag, single_file_rag
from tests.test_rag_errors_not_context import assistant, run


@pytest.fixture
def diagnostics(monkeypatch, capfd):
    def install(module):
        stream = io.StringIO()
        logger = logging.Logger(module.__name__, level=logging.DEBUG)
        logger.addHandler(logging.StreamHandler(stream))
        monkeypatch.setattr(module, "logger", logger)

        def check():
            captured = capfd.readouterr()
            text = captured.out + captured.err + stream.getvalue()
            assert "QUESTION_MARKER" not in text and "PRIVATE_" not in text
        return check
    return install


@pytest.mark.parametrize("module", [simple_rag, context_aware_rag, hierarchical_rag])
@pytest.mark.parametrize("mode", ["ok", "missing", "server", "transport", "bad_reply"])
def test_query_document_and_server_details_do_not_reach_diagnostics(monkeypatch, diagnostics, module, mode):
    check = diagnostics(module)
    monkeypatch.setattr(fast, "is_small_fast_model_configured", lambda owner: False)
    monkeypatch.setattr(module, "OrganizationConfigResolver", lambda owner: SimpleNamespace(
        get_knowledge_base_config=lambda: {"server_url":"https://example.invalid/PRIVATE_URL","api_token":"PRIVATE_AUTH"}))
    rows = [{"data":"PRIVATE_READING","similarity":0.9,
             "metadata":{"filename":"PRIVATE_FILE","file_url":"7/kb/document.html"}}]

    def answer(url, headers, json, timeout):
        assert timeout
        assert json["query_text"] == "QUESTION_MARKER"
        if mode == "transport":
            raise RuntimeError("PRIVATE_EXCEPTION")
        return SimpleNamespace(status_code=503 if mode == "server" else 200, text="PRIVATE_ERROR",
            json=lambda: {"results": rows if mode != "bad_reply" else ["PRIVATE_DATA"]})

    monkeypatch.setattr(module.requests, "post", answer)
    result = run(module.rag_processor, assistant(name="PRIVATE_NAME", system_prompt="PRIVATE_ROLE",
                 RAG_collections="" if mode == "missing" else "7"))
    if mode == "ok":
        assert "PRIVATE_READING" in result["context"] and result["sources"]
    else:
        assert not result["context"]
    check()


@pytest.mark.asyncio
async def test_optimizer_provider_details_are_not_logged(monkeypatch, diagnostics):
    check = diagnostics(fast)
    from lamb.completions.connectors import openai
    monkeypatch.setattr(fast, 'OrganizationConfigResolver', lambda owner: SimpleNamespace(
        get_small_fast_model_config=lambda: {'provider': 'openai', 'model': 'sample'},
        get_global_default_model_config=lambda: {}))
    monkeypatch.setattr(openai, 'llm_connect', AsyncMock(side_effect=RuntimeError('PRIVATE_UPSTREAM_DETAIL')))
    with pytest.raises(RuntimeError, match='PRIVATE_UPSTREAM_DETAIL'):
        await fast.invoke_small_fast_model([{'role': 'user', 'content': 'QUESTION_MARKER'}], 'user@example.invalid')
    check()


@pytest.mark.asyncio
@pytest.mark.parametrize("module", [context_aware_rag, hierarchical_rag])
@pytest.mark.parametrize("broken", [True, False])
async def test_optimizer_keeps_the_query_and_exception_private(monkeypatch, diagnostics, module, broken):
    check = diagnostics(module)
    monkeypatch.setattr(fast, "is_small_fast_model_configured",lambda owner: True)
    optimize = AsyncMock(return_value={"choices":[{"message":{"content":"PRIVATE_OPTIMIZED"}}]},
                         side_effect=ValueError("PRIVATE_EXCEPTION") if broken else None)
    monkeypatch.setattr(fast, "invoke_small_fast_model", optimize)
    query = await module._generate_optimal_query([{"role":"user","content":"QUESTION_MARKER"}],assistant())
    assert query == ("QUESTION_MARKER" if broken else "PRIVATE_OPTIMIZED")
    optimize.assert_awaited_once()
    check()


def test_single_file_does_not_log_path_or_configuration(monkeypatch, diagnostics):
    check = diagnostics(single_file_rag)
    from lamb import uploaded_files
    monkeypatch.setattr(uploaded_files,"document_for_owner",lambda file_path, owner:"/PRIVATE_FILE/absent.md")
    result = run(single_file_rag.rag_processor, assistant(metadata=json.dumps({"file_path":"PRIVATE_NAME.md"})))
    assert not result["context"]
    check()
