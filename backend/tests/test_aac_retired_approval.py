"""Resolve an actual saved proposal after its pinned pack has been retired."""
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from lamb.aac import router
from lamb.aac.agent.loop import AgentLoop
from lamb.aac.approval_controls import action_id
from lamb.aac.brief import session_brief
from lamb.aac.liteshell.http_client import AsyncLambClient
from lamb.aac.pack_loader import load_pack
from lamb.aac.session_guidance import POLICY_VERSION
from lamb.aac.session_manager import AACSessionManager
from lamb.auth_context import _build_auth_context
from tests.aac_knowledge_fixtures import CAPABILITIES
from tests.test_admin_keys import assistant, place


@pytest.mark.parametrize("decision", ["reject", "approve"])
def test_real_approval_once_then_refresh_history_once(place, decision, monkeypatch):
    client = TestClient(place["client"].app)
    user, headers = place["people"]["member"]
    auth = _build_auth_context(headers["Authorization"].split()[1])
    aid = assistant(place["db"], user["organization_id"], user["email"], "Retired " + uuid4().hex[:8], False)
    command = f"lamb assistant update {aid} --description exact"
    pending = {"command": command, "action_key": "assistant.update", "tool_call_id": "saved"}
    retired = "1.11.17"
    with pytest.raises(ValueError, match="not installed"):
        load_pack(version=retired)
    brief = session_brief(auth, "en", CAPABILITIES, {}, load_pack())
    brief.update(pack_version=retired, pack_hash="retired")
    state = {"brief": brief, "pack_version": retired, "pack_hash": "retired", "policy_version": POLICY_VERSION,
             "system_prompt": "Instructions from the retired pack.", "active_snapshot": "saved", "started": True}
    messages = [{"role": "user", "content": "Original request"}]
    mgr = AACSessionManager()
    sid = mgr.create_session(user["email"], user["organization_id"])["id"]
    mgr.update_conversation(sid, user["email"], messages, pending_action=pending, skill_info=state)
    path = f"/creator/aac/sessions/{sid}/message"
    body = {"message": "My decision", "approval": {"action_id": action_id(pending), "decision": decision}}

    # Only model replies are synthetic. Session storage, proposal checks, shell,
    # HTTP permissions and assistant persistence all use the application.
    monkeypatch.setattr(router, "_resolve_agent_llm", lambda *args: (SimpleNamespace(close=AsyncMock()), "fixture"))
    monkeypatch.setenv("AAC_SESSION_LOGGING", "false")
    monkeypatch.setattr(AgentLoop, "_run_agent_loop", AsyncMock(return_value="Reply"))
    writes = []
    put = AsyncLambClient.put

    async def tracked_put(self, url, **kwargs):
        writes.append((url, kwargs.get("json", {}).get("description")))
        return await put(self, url, **kwargs)

    monkeypatch.setattr(AsyncLambClient, "put", tracked_put)

    def read():
        return mgr.get_session(sid, user["email"])

    def description():
        response = client.get(f"/creator/assistant/get_assistant/{aid}", headers=headers)
        assert response.status_code == 200
        result = response.json()
        return result.get("data", result)["description"]

    original = description()
    assert original != "exact"
    assert read()["pending_action"] == pending
    result = client.post(path, headers=headers, json=body)
    assert result.status_code == 200, result.text[:220]
    saved = read()
    assert saved["pending_action"] is None
    assert saved["skill_info"]["pack_version"] == retired
    assert saved["conversation"][0] == messages[0]
    assert client.post(path, headers=headers, json=body).status_code == 409
    if decision == "approve":
        assert writes == [(f"/creator/assistant/update_assistant/{aid}", "exact")], saved["tool_audit"]
        assert description() == "exact"
        assert [(a["command"], a["success"]) for a in saved["tool_audit"]] == [(command, True)]
    else:
        assert not writes and not saved["tool_audit"]
        assert description() == original

    before = copy.deepcopy(saved["conversation"])
    for message in ("First follow-up", "Second follow-up"):
        answer = client.post(path, headers=headers, json={"message": message})
        assert answer.status_code == 200, answer.text[:200]
        updated = read()
        assert updated["skill_info"]["pack_version"] == load_pack().version
        assert updated["skill_info"]["system_prompt"] != state["system_prompt"]
        assert updated["conversation"][:len(before)] == before
        # The synthetic model adds no messages. Only the knowledge refresh can add this notice.
        assert sum(m["role"] == "assistant" for m in updated["conversation"][len(before):]) == 1
    assert len(writes) == int(decision == "approve")
