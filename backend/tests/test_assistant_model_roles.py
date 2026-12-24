"""An assistant follows its host organization without storing a transient provider choice."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from lamb import access_keys
from lamb.auth_context import _build_auth_context
from lamb.completions import main as runner
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from tests.test_admin_keys import place


def settings(default="general", fast="tiny", *, fast_enabled=True):
    return {"features": {"api_access": True}, "setups": {"default": {
        "global_default_model": {"provider": "openai", "model": default},
        "small_fast_model": {"provider": "ollama", "model": fast} if fast else {},
        "providers": {
            "openai": {"enabled": True, "models": ["general", "next"], "default_model": "general",
                       "api_key": "do-not-export"},
            "ollama": {"enabled": fast_enabled, "models": ["tiny", "local"], "default_model": "local"},
        },
    }}}


@pytest.fixture
def school(place):
    user, headers = place["people"]["member"]
    org = place["orgs"]["home"]
    db, client = place["db"], place["client"]
    db.update_organization_config(org, settings())

    def create(metadata=None):
        data = {"name": "Choice " + uuid4().hex[:8], "description": "Fixture", "system_prompt": "Teach",
                "prompt_template": "{user_input}"}
        if metadata is not None:
            data["metadata"] = json.dumps(metadata)
        return client.post("/creator/assistant/create_assistant", headers=headers, json=data)

    def update(aid, metadata, field="metadata"):
        return client.put(f"/creator/assistant/update_assistant/{aid}", headers=headers,
                          json={field: json.dumps(metadata)})

    def stored(aid):
        return json.loads(db.get_assistant_by_id(aid).api_callback)

    return SimpleNamespace(user=user, org=org, client=client, headers=headers, db=db, create=create,
                           update=update, stored=stored)


@pytest.mark.parametrize("role", ["default", "fast"])
def test_create_edit_export_then_change_between_role_and_name(school, role):
    created = school.create({"model_role": role, "temperature": "lowest"})
    assert created.status_code == 201, created.text
    aid = created.json()["assistant_id"]
    assert school.update(aid, {"temperature": "high"}).status_code == 200
    current = school.stored(aid)
    assert current == {"model_role": role, "temperature": "high", "prompt_processor": "simple_augment",
                       "rag_processor": "no_rag"}
    response = school.client.get(f"/creator/assistant/export/{aid}", headers=school.headers)
    assert response.status_code == 200
    exported = response.json()
    assert json.loads(exported["api_callback"]) == current
    assert "do-not-export" not in response.text

    assert school.update(aid, {"connector": "openai", "llm": "next"}).status_code == 200
    assert "model_role" not in school.stored(aid)
    assert school.stored(aid)["llm"] == "next"
    assert school.update(aid, {"model_role": "fast"}, "api_callback").status_code == 200
    assert school.stored(aid) == {**current, "model_role": "fast"}


def test_default_creation_stores_no_provider_snapshot(school):
    created = school.create()
    assert created.status_code == 201, created.text
    assert school.stored(created.json()["assistant_id"]) == {
        "model_role": "default", "prompt_processor": "simple_augment", "rag_processor": "no_rag"}


@pytest.mark.parametrize("invalid", [
    {"model_role": None}, {"model_role": "custom"}, {"model_role": True}, {"model_role": []},
    {"model_role": "fast", "connector": "openai"}, {"model_role": "default", "llm": "next"},
])
def test_mixed_or_unknown_roles_cannot_overwrite_saved_selection(school, invalid):
    selection = {"connector": "openai", "llm": "general"}
    aid = school.create(selection).json()["assistant_id"]
    original = school.stored(aid)
    for result in (school.create(invalid), school.update(aid, invalid)):
        assert result.status_code in {400, 422} and "model_role" in result.text
    assert school.stored(aid) == original


@pytest.mark.parametrize("fast,enabled", [(None, True), ("retired", True), ("tiny", False)])
def test_fast_follows_default_until_the_configured_model_is_usable(school, fast, enabled):
    school.db.update_organization_config(school.org, settings("next", fast, fast_enabled=enabled))
    resolver = OrganizationConfigResolver(school.user["email"])
    target = resolver.resolve_model_for_completion(model_role="fast", available_providers={"openai", "ollama"})
    assert target == {"provider": "openai", "model": "next"}


def test_roles_cannot_route_into_debug_or_image_generation(school):
    config = settings()
    setup = config["setups"]["default"]
    setup["providers"] = {"bypass": {"models": ["debug-bypass"]}, "google": {"models": ["picture"]}}
    setup["small_fast_model"] = {"provider": "banana_img", "model": "picture"}
    setup["global_default_model"] = {"provider": "bypass", "model": "debug-bypass"}
    school.db.update_organization_config(school.org, config)
    owner = SimpleNamespace(owner=school.user["email"])
    for role in ("default", "fast"):
        with pytest.raises(HTTPException) as unavailable:
            runner.resolve_completion_config(owner, {"model_role": role})
        assert unavailable.value.status_code == 503
    bypass = {"connector": "bypass", "llm": "debug-bypass"}
    assert runner.resolve_completion_config(owner, bypass) == bypass


def test_a_named_assistant_stays_named_on_unrelated_edit_and_can_recover(school):
    aid = school.create({"connector": "ollama", "llm": "tiny"}).json()["assistant_id"]
    original = school.stored(aid)
    school.db.update_organization_config(school.org, settings(fast_enabled=False))
    assert school.update(aid, {"temperature": "lowest"}).status_code == 200
    assert school.stored(aid) == {**original, "temperature": "lowest"}
    current = school.db.get_assistant_by_id(aid)
    assert runner.resolve_completion_config(current, school.stored(aid))["llm"] == "general"
    school.db.update_organization_config(school.org, settings())
    assert runner.resolve_completion_config(current, school.stored(aid))["llm"] == "tiny"


def test_capabilities_distinguish_configured_selection_from_temporary_discovery(school, monkeypatch):
    empty_catalogue = {"connectors": {"ollama": {"available_llms": []}, "openai": {"available_llms": []},
                                      "bypass": {"available_llms": ["debug-bypass"]}}}
    monkeypatch.setattr(runner, "list_processors_and_connectors", AsyncMock(return_value=empty_catalogue))

    def capabilities():
        response = school.client.get("/creator/assistant/capabilities", headers=school.headers)
        assert response.status_code == 200, response.text
        assert "do-not-export" not in response.text
        return response.json()

    caps = capabilities()
    assert caps["model_roles"] == {
        "default": {"connector": "openai", "llm": "general"},
        "fast": {"connector": "ollama", "llm": "tiny", "uses_default": False},
    }
    assert caps["enabled_text_models"] == {"openai": ["general", "next"], "ollama": ["tiny", "local"]}
    config = settings("next", fast_enabled=False)
    config["setups"]["default"]["providers"]["openai"]["models"] = []
    school.db.update_organization_config(school.org, config)
    caps = capabilities()
    assert caps["enabled_text_models"] == {"openai": None}
    assert caps["model_roles"]["fast"] == {"connector": "openai", "llm": "next", "uses_default": True}


@pytest.mark.asyncio
async def test_actual_runner_re_resolves_both_roles_on_every_call(school, monkeypatch):
    create = school.create({"model_role": "fast", "temperature": "lowest"})
    aid = create.json()["assistant_id"]
    captured = []
    original = runner.load_and_validate_plugins

    async def receive(**kwargs):
        captured.append((kwargs["llm"], kwargs["temperature_preset"]))
        return {"choices": [{"message": {"content": "Answer", "role": "assistant"}}]}

    def plugins(config):
        processors, connectors, retrieval = original(config)
        return processors, {**connectors, "openai": receive, "ollama": receive}, retrieval

    monkeypatch.setattr(runner, "load_and_validate_plugins", plugins)

    async def ask():
        result = await runner.run_lamb_assistant(
            {"messages": [{"role": "user", "content": "Example"}], "stream": False},
            aid, key=access_keys.for_creator(school.db, _build_auth_context(school.headers["Authorization"].split()[-1])))
        assert result.status_code == 200, result.body

    await ask()
    school.db.update_organization_config(school.org, settings(fast="local"))
    await ask()
    school.db.update_organization_config(school.org, settings("next", fast_enabled=False))
    await ask()
    assert school.stored(aid)["model_role"] == "fast" and "llm" not in school.stored(aid)
    assert school.update(aid, {"model_role": "default"}).status_code == 200
    await ask()
    school.db.update_organization_config(school.org, settings("general"))
    await ask()
    assert captured == [(m, "lowest") for m in ("tiny", "local", "next", "next", "general")]

    # The assessment module uses its activity key and the same ordinary assistant.
    from lamb.lti_activity_manager import LtiActivityManager
    from lamb.modules.file_evaluation.evaluator_client import EvaluatorClient
    activity = LtiActivityManager().configure_activity(
        "assessment-" + uuid4().hex, school.org, [aid], school.user["email"],
        activity_name="Role test", activity_type="file_evaluation")
    key = access_keys.for_activity(school.db, activity["id"])
    school.db.update_organization_config(school.org, settings("next"))
    result = await EvaluatorClient.evaluate_text("Synthetic answer", aid, "Exercise", "system_prompt", key=key)
    assert result["success"] and captured[-1] == ("next", "lowest")
    assert len(captured) == 6


def test_teacher_can_choose_a_text_model_for_a_retired_assistant(school):
    from contextlib import closing

    aid = school.create({"connector": "openai", "llm": "general"}).json()["assistant_id"]
    retired = {**school.stored(aid), "connector": "banana_img", "llm": "image"}
    with closing(school.db.get_connection()) as c, c:
        c.execute(f"UPDATE {school.db.table_prefix}assistants SET api_callback=? WHERE id=?",
                  (json.dumps(retired), aid))
    assert school.update(aid, {"connector": "openai", "llm": "next"}).status_code == 200
    current = school.db.get_assistant_by_id(aid)
    assert runner.resolve_completion_config(current, school.stored(aid))["llm"] == "next"
