"""Cross-client acceptance tests for Creator's assistant and test-case requests."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from creator_interface import assistant_router as assistants
from lamb.auth_context import get_auth_context
from lamb.services import test_router as cases

CREATE = "/assistant/create_assistant"
UPDATE = "/assistant/update_assistant/7"
TESTS = "/assistant/7/tests/"
REQUIRED = {"connector": "openai", "prompt_processor": "simple_augment",
            "llm": "fixture", "rag_processor": "no_rag"}


@pytest.fixture
def api(monkeypatch):
    user = {"id": 9, "email": "teacher@test.invalid", "organization_id": 2}
    auth = Mock(user=user)
    current = SimpleNamespace(
        owner=user["email"], name="9_botany", description="Trees", system_prompt="Original",
        prompt_template="{user_input}", RAG_Top_k=3, RAG_collections="",
        api_callback=json.dumps({**REQUIRED, "extension": {"a": 42}}))
    db = Mock()
    db.get_assistant_by_name.return_value = None
    db.add_assistant.return_value = 7
    db.get_assistant_by_id_with_publication.return_value = {
        "id": 7, "enabled": True, "group_id": "group", "name": current.name, "description": current.description, "owner": current.owner}
    service = Mock()
    service.get_assistant_by_id.return_value = current
    service.update_assistant.return_value = True
    service.get_scenario.return_value = {"id": "test", "assistant_id": 7}
    service.run_all_scenarios = AsyncMock(return_value=[])
    service.create_scenario.return_value = {"id": "test"}
    monkeypatch.setattr(assistants, "db_manager", db)
    monkeypatch.setattr(assistants, "AssistantService", lambda: service)
    monkeypatch.setattr(cases, "TestService", lambda: service)
    app = FastAPI()
    app.include_router(assistants.router, prefix="/assistant")
    app.include_router(cases.router)
    app.dependency_overrides[get_auth_context] = lambda: auth
    with TestClient(app, headers={"Authorization": "Bearer fixture"}) as cli:
        yield cli, db, service


@pytest.mark.parametrize("as_string", [True, False])
def test_create_object_and_json_string_reach_database_as_json(api, as_string):
    cli, db, service = api
    response = cli.post(CREATE, json={"name": "botany", "metadata": json.dumps(REQUIRED) if as_string else REQUIRED})
    assert response.status_code in {200, 201}, response.text
    assert json.loads(db.add_assistant.call_args.args[0].api_callback) == REQUIRED


@pytest.mark.parametrize("key", ["metadata", "api_callback"])
def test_partial_edit_honors_aliases_and_preserves_service_fields(api, key):
    cli, db, service = api
    response = cli.put(UPDATE, json={key: {"llm": "different"}, "instructions": "Updated"})
    assert response.status_code == 200, response.text
    saved = service.update_assistant.call_args.args[1]
    assert saved.owner == "teacher@test.invalid"
    assert saved.system_prompt == "Updated"
    assert saved.description == "Trees"
    assert json.loads(saved.api_callback) == {**REQUIRED, "llm": "different", "extension": {"a": 42}}


@pytest.mark.parametrize("key", ["metadata", "api_callback"])
@pytest.mark.parametrize("as_string", [True, False])
@pytest.mark.parametrize("config", [
    REQUIRED,
    {"model_role": "default", "prompt_processor": "simple_augment", "rag_processor": "no_rag"},
])
@pytest.mark.parametrize("change", [{"vision": True}, {"image_generation": False}])
def test_partial_capability_edit_preserves_unmentioned_settings(api, key, as_string, config, change):
    cli, _, service = api
    current = service.get_assistant_by_id.return_value
    settings = {"vision": False, "image_generation": True, "extension": {"provider_option": 7}}
    prior = {**config, "capabilities": settings, "temperature": "standard"}
    current.api_callback = json.dumps(prior)
    patch = {"capabilities": change}
    response = cli.put(UPDATE, json={key: json.dumps(patch) if as_string else patch})
    assert response.status_code == 200, response.text
    saved = service.update_assistant.call_args.args[1]
    assert json.loads(saved.api_callback) == {**prior, "capabilities": {**settings, **change}}


@pytest.mark.parametrize("incoming,expected", [
    ({"capabilities": {}}, {}),
    ({"capabilities": None}, None),
    ({**REQUIRED, "capabilities": {"vision": False}}, {"vision": False}),
    ({"model_role": "default", "prompt_processor": "simple_augment", "rag_processor": "no_rag",
      "capabilities": {"vision": False}}, {"vision": False}),
])
def test_explicit_clear_and_complete_form_still_replace_capabilities(api, incoming, expected):
    cli, _, service = api
    current = service.get_assistant_by_id.return_value
    current.api_callback = json.dumps({**REQUIRED, "capabilities": {"vision": True, "image_generation": True}})
    response = cli.put(UPDATE, json={"metadata": incoming})
    assert response.status_code == 200, response.text
    saved = service.update_assistant.call_args.args[1]
    assert json.loads(saved.api_callback)["capabilities"] == expected


def test_current_values_win_over_legacy_spellings(api):
    cli, db, service = api
    response = cli.put(UPDATE, json={"system_prompt": "", "instructions": "ignored",
                                     "metadata": REQUIRED, "api_callback": {"llm": "ignored"}})
    assert response.status_code == 200, response.text
    saved = service.update_assistant.call_args.args[1]
    assert saved.system_prompt == ""
    assert json.loads(saved.api_callback) == REQUIRED


@pytest.mark.parametrize("data,field", [
    ([], "body"), ({"name": 9}, "name"), ({"metadata": "bad json"}, "metadata"),
    ({"metadata": "[1]"}, "metadata"), ({"metadata": {"llm": []}}, "metadata.llm"),
    ({"metadata": {"connector": True}}, "metadata.connector"),
    ({"prompt_template": {}}, "prompt_template"), ({"RAG_collections": [7]}, "RAG_collections"),
])
def test_invalid_input_never_replaces_stored_metadata(api, data, field):
    cli, db, service = api
    for response in (cli.put(UPDATE, json=data), cli.post(CREATE, json=data)):
        assert response.status_code == 400
        assert response.json()["detail"]
        assert response.headers["X-Lamb-Error"] == "invalid_input"
        assert response.headers["X-Lamb-Field"] == field
    service.update_assistant.assert_not_called()
    db.add_assistant.assert_not_called()


@pytest.mark.parametrize("body", [
    {"messages": []}, {"messages": "not a list"}, {"messages": [1]},
    {"messages": [{"role": [], "content": "question"}]}, {"message": " "},
    {"message": "ok", "messages": []}, {"description": {}}, {"tags": 1},
])
def test_same_message_checks_on_create_and_edit(api, body):
    cli, db, service = api
    for result in (cli.post(TESTS+"scenarios", json={"title": "Botany", **body}),
                   cli.put(TESTS+"scenarios/test", json=body)):
        assert result.status_code == 400
        assert result.headers["X-Lamb-Field"]
    service.create_scenario.assert_not_called()
    service.update_scenario.assert_not_called()


def test_single_message_and_expected_behavior_edits(api):
    cli, db, service = api
    assert cli.post(TESTS+"scenarios", json={"title": " Botany ", "message": " Oak "}).status_code == 200
    assert service.create_scenario.call_args.kwargs["messages"] == [{"role": "user", "content": "Oak"}]
    assert cli.put(TESTS+"scenarios/test", json={"message": " Fir ", "expected_behavior": ""}).status_code == 200
    service.update_scenario.assert_called_once_with(
        "test", {"messages": [{"role": "user", "content": "Fir"}], "expected_behavior": ""})


@pytest.mark.parametrize("body", [b'[1]', b'{', b'{"scenario_id":""}', b'{"scenario_id":null}',
                                  b'{"case_id":"test"}', b'{"debug_bypass":"false"}', b'{"request_id":false}'])
def test_invalid_selector_does_not_run_the_whole_suite(api, body):
    cli, db, service = api
    result = cli.post(TESTS+"run", content=body)
    assert result.status_code == 400
    assert result.headers["X-Lamb-Field"]
    service.run_all_scenarios.assert_not_called()
    service.run_scenario.assert_not_called()


def test_run_all_supports_no_body_or_empty_json(api):
    cli, db, service = api
    assert cli.post(TESTS+"run").json() == {"runs": [], "count": 0}
    assert cli.post(TESTS+"run", json={}).json() == {"runs": [], "count": 0}
    assert service.run_all_scenarios.await_count == 2


@pytest.mark.parametrize("bad", [{"notes": []}, {"evaluator": []}, {"dimensions": 21}, {"verdict": 1}])
def test_evaluation_has_typed_fields_before_saving(api, bad):
    cli, db, service = api
    response = cli.post(TESTS+"runs/run/evaluate", json={"verdict": "good", **bad})
    assert response.status_code == 400
    service.create_evaluation.assert_not_called()



@pytest.mark.asyncio
@pytest.mark.parametrize("command, args, data", [
    ("test_update", ["7", "case"], {"message": " "}),
    ("test_add", ["7", " "], {"message": "hello"}),
    ("test_add", ["7", "title"], {"messages": "{"}),
    ("test_add", ["7", "title"], {"messages": '[{"role":[],"content":"text"}]'}),
    ("test_run", ["7"], {"case": ""}),
    ("test_run", ["7"], {"s": True}),
])
async def test_liteshell_rejects_bad_inputs_without_http(command, args, data):
    from lamb.aac.liteshell import commands
    http = SimpleNamespace(put=AsyncMock(), post=AsyncMock())
    ctx = SimpleNamespace(http=http, knowledge={})
    with pytest.raises(ValueError):
        await getattr(commands, command)(ctx, args, data)
    http.post.assert_not_awaited()
    http.put.assert_not_awaited()
