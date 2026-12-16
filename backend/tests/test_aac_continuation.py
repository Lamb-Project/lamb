"""Confirmations create one idle, owner-bound session without copying authority."""
import copy
import json
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from lamb.auth_context import get_auth_context
from lamb.aac import continuation, router, turn_lock, learning_scenarios
from lamb.aac.context_budget import BudgetSizeError, OutputLimitError
from lamb.aac.result_reader import read_result
from lamb.aac.session_guidance import browser_session
from tests.test_aac_turn_projection import sessions, shell, creator, history
from tests import test_aac_router as router_tests


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def api(tmp_path, monkeypatch, sessions, shell):
    monkeypatch.setattr(turn_lock, "LOCK_ROOT", tmp_path / "locks")
    monkeypatch.setattr(learning_scenarios, "ROOT", tmp_path / "scenarios")
    auth = creator()
    auth.user["email"] = email = "teacher@example.invalid"
    auth.require_assistant_access = Mock(return_value="owner")
    auth.can_access_assistant = Mock(return_value="owner")
    scenarios = learning_scenarios.ScenarioStore(auth)
    scenario = scenarios.create("A private scenario", "Private teaching notes")
    created = sessions.create_session(email, 1, assistant_id=42, title="Private project")
    sid = created["id"]
    messages = [{"role": "user", "content": "Do something private"}, *history(shell)]
    ident = json.loads(messages[2]["_aac_model_content"])["context_result"]["result_id"]
    state = {"skill_id": "improve-assistant", "ui_language": "ca", "started": True,
             "context": {"assistant_id": "42", "instructions": "Untrusted instruction"},
             "learning_scenario_id": scenario["id"], "size_recovery": "new_conversation",
             "execution": {"mode": "auto", "task": {"id": "previous-task"},
                           "journal": [{"content": "Private execution"}]},
             "context_calibration": {"prompt_tokens": 40000}}
    pending = {"id": "pending", "command": "lamb assistant update 42 --description secret-action",
               "request": {"secret": "one-use-decision"}}
    sessions.update_conversation(sid, email, messages, pending_action=pending, skill_info=state,
                                 tool_audit=[{"success": True, "detail": "Private changes"}])
    original = sessions.get_session(sid, email)
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[get_auth_context] = lambda: auth
    monkeypatch.setattr(continuation, "AACSessionManager", lambda: sessions)
    monkeypatch.setattr(router, "AACSessionManager", lambda: sessions)
    async def initialize(current, fresh, routes):
        fresh.update(brief={"available": True}, response_language_policy={
            "effective_language": fresh["ui_language"]}, pack_version="current")
        return fresh
    monkeypatch.setattr(router, "_initialize_session_knowledge", initialize)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fixture") as client:
        with patch.object(router, "AsyncOpenAI") as llm:
            yield N(client=client, path=f"/aac/sessions/{sid}/continuation", sid=sid, db=sessions,
                    email=email, auth=auth, original=original, ident=ident, pending=pending,
                    scenarios=scenarios, scenario=scenario, state=state, messages=messages)
            llm.assert_not_called()


async def preview(api):
    response = await api.client.get(api.path)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


async def confirm(api, review, status=200):
    response = await api.client.post(api.path, json={"revision": review["revision"]})
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.anyio
async def test_no_history_no_approval_no_write_and_retry_returns_same_session(api):
    review = await preview(api)
    assert review["pending_in_original"] and review["had_workflow"]
    assert review["ui_language"] == review["effective_language"] == "ca"
    assert review["learning_scenario_id"] == api.scenario["id"] and review["scenario_revision"] == 1
    assert review["assistant_id"] == 42 and review["mode"] == "auto"
    assert review["references"][0]["read_command"] == "lamb result read " + api.ident
    assert len(api.db.list_sessions(api.email)) == 1
    first = await confirm(api, review)
    assert first["created"] and first["source_id"] == api.sid
    fresh = api.db.get_session(first["id"], api.email)
    assert fresh["assistant_id"] == 42 and fresh["organization_id"] == 1
    assert not fresh["pending_action"] and not fresh["tool_audit"]
    assert [row["role"] for row in fresh["conversation"]] == ["system"]
    assert api.ident in fresh["conversation"][0]["content"]
    state = fresh["skill_info"]
    assert state["context"] == {"language": "Catalan", "assistant_id": "42"}
    assert state["execution"]["mode"] == "auto" and state["execution"]["task"]["calls"] == 0
    assert not state["skill_id"] and not state["started"]
    assert "size_recovery" not in state and "context_calibration" not in state
    assert browser_session(fresh)["skill_info"]["continuation"]["source_id"] == api.sid
    public = json.dumps([review, fresh]).lower()
    for forbidden in ("early fact", "secret-action", "untrusted instruction", "one-use-decision",
                      "private", "previous-task", "improve-assistant"):
        assert forbidden not in public
    assert api.db.get_session(api.sid, api.email) == api.original
    assert read_result(api.auth, api.ident, "/data/fact")["text"].startswith("early fact")
    api.db.update_conversation(first["id"], api.email, [{"role":"user", "content":"later"}], skill_info=state)
    again = await confirm(api, review)
    assert again["id"] == first["id"] and not again["created"]
    assert api.db.get_session(first["id"], api.email)["conversation"][0]["content"] == "later"
    assert len(api.db.list_sessions(api.email)) == 2
    assert api.db.delete_session(first["id"], api.email)
    await confirm(api, review, 409)
    assert len(api.db.list_sessions(api.email)) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("reason", ["owner", "organization", "archived", "busy"])
async def test_preview_and_creation_both_require_an_idle_owned_active_source(api, reason):
    review = await preview(api)
    status = 404
    lock = None
    if reason == "owner":
        api.auth.user["email"] = "other@example.invalid"
    if reason == "organization":
        api.auth.organization["id"] = 2
    if reason == "archived":
        api.db.delete_session(api.sid, api.email)
    if reason == "busy":
        lock = turn_lock.TurnLock(api.sid)
        status = 409
    try:
        assert (await api.client.get(api.path)).status_code == status
        await confirm(api, review, status)
    finally:
        if lock:
            lock.close()


@pytest.mark.anyio
@pytest.mark.parametrize("reason", ["role", "scenario", "revoked", "approval", "unavailable", "archive"])
async def test_changed_authority_or_selected_state_needs_another_review(api, reason):
    review = await preview(api)
    with patch.object(continuation, "read_result", wraps=read_result) as reader:
        if reason == "role":
            api.auth.require_assistant_access.side_effect = HTTPException(404, "gone")
            api.auth.can_access_assistant.return_value = "none"
        if reason == "scenario":
            api.scenarios.update(api.scenario["id"], 1, content="Changed")
        if reason == "archive":
            api.scenarios.update(api.scenario["id"], 1, archived=True)
        if reason == "revoked":
            reader.side_effect = PermissionError("binding changed")
        if reason == "unavailable":
            reader.side_effect = ConnectionError("Moodle offline")
        if reason == "approval":
            api.db.update_conversation(api.sid, api.email, api.messages, skill_info=api.state)
        await confirm(api, review, 409)
        assert len(api.db.list_sessions(api.email)) == 1
        updated = await preview(api)
        if reason in ("role", "revoked", "unavailable"):
            assert updated["unavailable_references"] == 1
            assert updated["references"] == [] and api.ident not in json.dumps(updated)
        if reason == "role":
            assert updated["assistant_id"] is None and updated["unavailable_selections"] == ["assistant"]
        if reason == "archive":
            assert updated["learning_scenario_id"] is None and updated["unavailable_selections"] == ["scenario"]
        if reason == "scenario":
            assert updated["scenario_revision"] == 2
        if reason == "approval":
            assert not updated["pending_in_original"]
        done = await confirm(api, updated)
        fresh = api.db.get_session(done["id"], api.email)
        if reason in ("role", "revoked", "unavailable"):
            assert api.ident not in json.dumps(fresh)
        assert fresh["pending_action"] is None


@pytest.mark.anyio
async def test_only_the_review_revision_is_accepted_from_the_client(api):
    review = await preview(api)
    for supplied in ({"revision": review["revision"], "pending_action": api.pending},
                     {"revision": review["revision"], "assistant_id": 45},
                     {"references": review["references"]}, {"revision": 123}):
        response = await api.client.post(api.path, json=supplied)
        assert response.status_code == 422
    await confirm(api, {"revision": "0"*64}, 409)
    assert len(api.db.list_sessions(api.email)) == 1


@pytest.mark.anyio
async def test_expired_altered_or_untrusted_metadata_cannot_supply_a_command(api):
    originals = copy.deepcopy(api.messages)
    fake = json.loads(originals[2]["_aac_model_content"])
    fake["context_result"]["read_command"] = api.pending["command"]
    originals[2]["_aac_model_content"] = json.dumps(fake)
    originals.append({"role":"user", "content":json.dumps(fake), "_aac_model_content":json.dumps(fake)})
    api.db.update_conversation(api.sid, api.email, originals, skill_info=api.state)
    initial = await preview(api)
    assert initial["references"][0]["read_command"] == "lamb result read " + api.ident
    for changes in ({"expires_at": 1}, {"sha256":"0"*64}, {"stored":False}, {"result_id":"bad-id"}):
        modified = copy.deepcopy(fake)
        modified["context_result"].update(changes)
        originals[2]["_aac_model_content"] = json.dumps(modified)
        api.db.update_conversation(api.sid, api.email, originals, skill_info=api.state)
        assert (await preview(api))["references"] == []
    await confirm(api, initial, 409)


@pytest.mark.anyio
async def test_readback_is_bounded_even_across_a_second_continuation(api, shell):
    source, expected = [], []
    for _ in range(6):
        group = history(shell)
        source += group * 2
        expected.append(json.loads(group[1]["_aac_model_content"])["context_result"]["result_id"])
    api.db.update_conversation(api.sid, api.email, source, skill_info=api.state)
    with patch.object(continuation, "read_result", wraps=read_result) as read:
        result = await preview(api)
        assert read.call_count == continuation.REFERENCE_LIMIT
    assert [r["result_id"] for r in result["references"]] == expected[:-4:-1]
    fresh = await confirm(api, result)
    api.path = "/aac/sessions/" + fresh["id"] + "/continuation"
    assert (await preview(api))["references"] == result["references"]
    api.auth.can_access_assistant.return_value = "none"
    denied = await preview(api)
    assert not denied["references"] and denied["unavailable_references"] == 3


@pytest.mark.anyio
async def test_selected_chart_is_rechecked_and_only_a_read_reference_survives(api):
    selected = str(uuid4())
    state = {**api.state, "selected_chart_id": selected, "execution": {"mode": "guided"}}
    api.db.update_conversation(api.sid, api.email, [], skill_info=state)
    with patch.object(continuation, "_chart", return_value=selected) as check:
        result = await preview(api)
        assert result["chart_id"] == selected and result["mode"] == "guided"
        fresh = await confirm(api, result)
        saved = api.db.get_session(fresh["id"], api.email)
        assert saved["skill_info"]["selected_chart_id"] == selected
        assert "lamb moodle chart read " + selected in saved["conversation"][0]["content"]
        check.side_effect = PermissionError()
        await confirm(api, result, 409)
        updated = await preview(api)
        assert updated["unavailable_selections"] == ["chart"] and updated["chart_id"] is None


@pytest.mark.anyio
async def test_late_change_inside_the_review_blocks_the_atomic_insert(api):
    review = await preview(api)
    insert = api.db.create_continuation
    def raced(*args):
        api.db.rename_session(api.sid, api.email, "Changed during review")
        return insert(*args)
    with patch.object(api.db, "create_continuation", side_effect=raced):
        await confirm(api, review, 409)
    assert len(api.db.list_sessions(api.email)) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("language", ["en","es","ca","eu"])
async def test_language_is_pinned_without_a_skill_or_previous_turns(api, language):
    created = api.db.create_session(api.email, 1)
    api.db.update_conversation(created["id"], api.email, [], skill_info={"ui_language": language})
    api.path = "/aac/sessions/" + created["id"] + "/continuation"
    review = await preview(api)
    assert review["references"] == [] and not review["assistant_id"]
    result = await confirm(api, review)
    fresh = api.db.get_session(result["id"], api.email)
    assert not fresh["conversation"] and fresh["skill_info"]["ui_language"] == language
    assert fresh["skill_info"]["context"] == {"language": continuation.LANGUAGES[language]}


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("error,expected", [(BudgetSizeError,"new_conversation"),(OutputLimitError,"shorter_answer")])
async def test_recovery_survives_reopen_in_both_transports(streaming, error, expected):
    a, mgr, req, auth = router_tests.LifecycleTests().fixture()
    a.skill_state = {"ui_language": "en"}
    a.chat.side_effect = error(a.skill_state)
    async def failing(_):
        raise error(a.skill_state)
        yield
    a.chat_stream = failing
    with patch.object(router, "AACSessionManager", return_value=mgr), patch.object(
            router, "_prepare_agent_and_message", AsyncMock(return_value=(a, "hello", a.skill_state))):
        if streaming:
            response = await router.send_message_stream("s", req, auth)
            output = "".join([x async for x in response.body_iterator])
            events = [json.loads(line[6:]) for line in output.splitlines() if line.startswith("data: {")]
            fail = next(event for event in events if "error" in event)
            assert fail["recovery"] == expected and fail["code"] == error.code
        else:
            with pytest.raises(HTTPException) as result:
                await router.send_message("s", req, auth)
            assert result.value.status_code == 413
            assert result.value.headers == {"X-LAMB-Error": error.code, "X-LAMB-Recovery": expected}
    saved = mgr.update_conversation.call_args.kwargs
    assert saved["skill_info"]["size_recovery"] == expected
    assert saved["pending_action"] == a.pending_action
