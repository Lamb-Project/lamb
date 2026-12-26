"""An explicit file or rubric must reach the prompt before a model may answer."""
import json
import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from lamb import access_keys, conversations, uploaded_files
from lamb.completions import main as runner
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant
from lamb.lti_activity_manager import LtiActivityManager
from lamb.modules.file_evaluation.evaluator_client import EvaluatorClient
from lamb.services.test_service import TestService as ScenarioRunner


@pytest.fixture
def lab(tmp_path, monkeypatch):
    db = LambDatabaseManager()
    tag = uuid4().hex[:8]
    org = db.create_organization(f"rag-{tag}", "Synthetic school", config={"features": {}})
    editor = f"author-{tag}@example.invalid"
    db.create_creator_user(editor, "Synthetic author", uuid4().hex, organization_id=org)
    owner = db.get_creator_user_by_email(editor)
    monkeypatch.setattr(uploaded_files, "ROOT", tmp_path)
    doc = tmp_path / str(owner["id"]) / "lab.txt"
    doc.parent.mkdir()
    doc.write_text("SOURCE_MARKER", encoding="utf-8")

    def tutor(processor, **fields):
        settings = {"prompt_processor": "simple_augment", "rag_processor": processor,
                    "connector": "bypass", "llm": "full-conversation-bypass", **fields}
        return db.add_assistant(Assistant(
            name=f"{processor}-{tag}", organization_id=org, owner=editor,
            api_callback=json.dumps(settings), description="", system_prompt="Consult the source.",
            prompt_template="{context}\n{user_input}", pre_retrieval_endpoint="",
            post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=1, RAG_collections=""))

    file_id = tutor("single_file_rag", file_path=str(doc.relative_to(tmp_path)))
    rubric_id = tutor("rubric_rag", rubric_id=str(uuid4()))
    activity = LtiActivityManager().configure_activity(
        f"lab-{tag}", org, [file_id, rubric_id], editor, activity_name="Lab")
    key = access_keys.for_activity(db, activity["id"])
    return db, key, file_id, rubric_id, doc, editor


def question(stream=False):
    return {"messages": [{"role": "user", "content": "QUESTION_MARKER"}], "stream": stream}


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_missing_reference_stops_before_connector_and_returns_safe_error(lab, stream, monkeypatch):
    _, key, file_id, rubric_id, doc, _ = lab
    working = await runner.run_lamb_assistant(question(), file_id, key=key)
    assert working.status_code == 200 and b"SOURCE_MARKER" in working.body
    doc.rename(doc.with_suffix(".offline"))

    # Capture actual connector calls, including a connector invoked before the response is consumed.
    original = runner.load_and_validate_plugins
    connector = AsyncMock(side_effect=AssertionError("connector invoked"))

    def plugins(config):
        pps, connectors, rag = original(config)
        return pps, {**connectors, "bypass": connector}, rag

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)
    for assistant_id, kind in [(file_id, "file"), (rubric_id, "rubric")]:
        result = await runner.create_completion(question(stream), assistant_id, key=key)
        assert result.status_code == 422
        if stream:
            data = "".join([part.decode() if isinstance(part, bytes) else part async for part in result.body_iterator])
            assert data.startswith("data: ") and data.endswith("\n\n")
            error = json.loads(data[6:])["error"]
        else:
            error = json.loads(result.body)["error"]
        assert error["code"] == "required_source_unavailable"
        assert kind in error["message"] and "lab.txt" not in error["message"]
        assert "QUESTION_MARKER" not in error["message"]
    connector.assert_not_awaited()


@pytest.mark.asyncio
async def test_saved_chat_releases_failed_turn_without_an_answer(lab):
    db, key, file_id, _, doc, _ = lab
    with closing(db.get_connection()) as c, c:
        cid = conversations.new(c, db.table_prefix, key, file_id)
    doc.rename(doc.with_suffix(".offline"))
    with pytest.raises(HTTPException, match="required file") as refusal:
        await conversations.turn(db, key, cid, "Question", 0, uuid4())
    assert refusal.value.status_code == 422
    with closing(db.get_connection()) as c:
        c.row_factory = sqlite3.Row
        row = conversations.load(c, db.table_prefix, key, cid)
        assert row["pending_key"] is None and row["pending_since"] is None
        # Refused before the model was called: the question is still the writer's draft.
        assert conversations.messages(row) == []


@pytest.mark.asyncio
async def test_empty_file_blocks_a_saved_scenario_and_missing_rubric_cannot_be_graded(lab):
    from lamb.auth import create_token
    from lamb.auth_context import _build_auth_context

    db, key, file_id, rubric_id, doc, editor = lab
    owner = db.get_creator_user_by_email(editor)
    auth = _build_auth_context(create_token({"sub": str(owner["id"]), "email": editor, "role": "user"}))
    doc.write_text("   \n", encoding="utf-8")
    tests = ScenarioRunner()
    scenario = tests.create_scenario(file_id, "check", question()["messages"], editor)
    with pytest.raises(ValueError, match="required file"):
        await tests.run_scenario(file_id, scenario["id"], question()["messages"], auth)
    assert tests.list_runs(file_id) == []
    result = await EvaluatorClient.evaluate_text("submission", rubric_id, key=key)
    assert not result["success"] and "required rubric" in result["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("processor, result, allowed", [
    ("simple_rag", {"context": "", "sources": []}, True),
    ("single_file_rag", {}, False),
    ("single_file_rag", {"context": "stale", "error": "private path"}, False),
    ("rubric_rag", {"context": "", "sources": []}, False),
    ("rubric_rag", {"context": "criteria"}, True),
    ("rubric_rag", {"context": "", "system_context": "criteria"}, True),
])
async def test_only_fixed_sources_require_content(processor, result, allowed):
    async def get():
        return await runner.get_rag_context(question(), {processor: lambda **kw: result}, processor, None)

    if allowed:
        assert await get() == result
    else:
        with pytest.raises(runner.RequiredSourceError) as error:
            await get()
        assert "private path" not in str(error.value)
