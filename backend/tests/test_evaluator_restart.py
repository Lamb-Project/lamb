"""Check the real second model request after moving from evaluator design to testing."""
import json
from types import SimpleNamespace

import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_evaluator_checkpoints_reach_provider_after_another_workflow_loads(streaming):
    """Resume a saved session, route a test request and inspect the next model input."""
    from unittest.mock import patch

    from lamb.aac import router
    from tests.aac_knowledge_fixtures import knowledge_dependencies
    from tests.test_aac_legacy import Provider, message, turn

    # The evaluator guide lives on the development line until its promotion.
    settings = {"aac": {"pack_line": "beta", "pack_dev_mode": True}}
    auth = SimpleNamespace(user={"email": "teacher@example.test", "id": 7},
                           organization={"id": 1, "config": {"setups": {"default": settings}}}, is_system_admin=False, is_org_admin=False)
    provider = Provider([message("I have a draft."), message("Which example should I use?")])
    session = {"id": "evaluator-handoff", "conversation": []}
    question = "I need an evaluator for lab 3. Students must show a real run."
    follow_up = "Edit test scenario abc for assistant 87 using test-and-evaluate."
    with knowledge_dependencies(), patch.object(router, "SessionLogger"), patch.object(
            router, "_resolve_agent_llm", return_value=(provider, "fake")):
        first, text, state = await router._prepare_agent_and_message(auth, session, question)
        assert state["skill_id"] == "design-evaluator"
        await turn(first, streaming, text)

        # Cross the same JSON boundary as reopening the session on the next turn.
        saved = json.loads(json.dumps({**session, "skill_info": state, "conversation": first.conversation}))
        second, text, state = await router._prepare_agent_and_message(auth, saved, follow_up)
        assert state["skill_id"] == "test-and-evaluate"
        assert str(state["context"]["assistant_id"]) == "87"
        await turn(second, streaming, text)

    assert len(provider.calls) == 2
    before, after = [call["messages"] for call in provider.calls]
    for request in (before, after):
        assert request[0]["role"] == "system"
        policy = " ".join(request[0]["content"].split())
        assert "ask which situations" in policy
        assert "after saving the evaluator" in policy
        assert "offer a short test" in policy and "invented" in policy
    guides = [" ".join(m["content"].split()) for m in after if m["role"] == "user"
              and m["content"].startswith("[System: Workflow instructions]")]
    assert len(guides) == 2
    assert "Active workflow: design-evaluator" in guides[0] and "before saving" in guides[0]
    assert "Active workflow: test-and-evaluate" in guides[1] and "before running" in guides[1]
    assert "missing command" in guides[1] and "missing output" in guides[1]
    assert any(m["role"] == "user" and question in m["content"] for m in after)
    assert sum(m["role"] == "user" and follow_up in m["content"] for m in after) == 1
    assert second.pending_action is None
