"""An installed activity is selected by its stable key and only receives its own fields."""
from collections import Counter
import sqlite3

from fastapi import APIRouter
import pytest

from lamb import modules
from lamb.modules.base import ActivityModule, SetupField
from lamb.modules.chat import ChatModule
from tests.test_lti_modules_without_assistants import env


class FixtureModule(ChatModule):
    name = "fixture"
    display_name = "Synthetic activity"
    description = "Check the extension contract"
    requires_assistants = False

    def __init__(self):
        self.received = []

    def get_setup_fields(self):
        return [
            SetupField(name="label", label="Label", field_type="text", required=True),
            SetupField(name="level", label="Level", field_type="radio", required=True,
                       options=[{"label":"Introductory", "value":"intro"}, {"label":"Further", "value":"more"}]),
            SetupField(name="public_label", label="Display the label", field_type="checkbox"),
        ]

    def on_activity_configured(self, activity_id, setup_data):
        self.received.append((activity_id, setup_data))

    def configured_redirect(self, public_base, *args, **kwargs):
        return public_base + "/synthetic"


@pytest.fixture
def installed(monkeypatch, env):
    monkeypatch.setattr(modules, "_registry", dict(modules._registry))
    module = FixtureModule()
    modules.register_module(module)
    return module


def test_discovery_is_repeatable_and_all_module_apis_are_mounted_once():
    modules.discover_modules()
    active = modules.get_all_modules()
    modules.discover_modules()
    assert active == modules.get_all_modules()
    assert {"chat","file_evaluation","llm_access"}.issubset({m.name for m in active})
    from lamb.main import app
    installed = Counter((path.path,verb) for path in app.routes for verb in getattr(path,"methods",()))
    for module in active:
        assert modules.get_module(module.name) is module
        assert isinstance(module, ActivityModule)
        for router in module.get_routers():
            assert isinstance(router, APIRouter)
            for path in router.routes:
                for method in getattr(path,"methods",()):
                    assert installed[(f"/v1/modules/{module.name}{path.path}",method)] == 1
        with sqlite3.connect(":memory:") as db:
            for _ in range(2):
                for statement in module.get_migrations():
                    if statement.strip():
                        db.execute(statement)
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_duplicate_registration_cannot_steal_an_existing_launch(installed):
    modules.register_module(installed)
    with pytest.raises(ValueError,match="Duplicate"):
        modules.register_module(FixtureModule())
    assert modules.get_module("fixture") is installed


@pytest.mark.parametrize("problem", ["name","label","flag","field","choice","reserved","duplicate"])
def test_a_malformed_extension_does_not_replace_the_installed_registry(installed, problem):
    other = FixtureModule()
    other.name = "second"
    fields = other.get_setup_fields()
    if problem == "name":
        other.name = "two/parts"
    if problem == "label":
        other.display_name = ""
    if problem == "flag":
        other.requires_assistants = "false"
    if problem == "field":
        fields[0].field_type = "unrendered"
    if problem == "choice":
        fields[1].options.append(fields[1].options[0])
    if problem == "reserved":
        fields[0].name = "configured_by_email"
    if problem == "duplicate":
        fields.append(fields[0])
    other.get_setup_fields = lambda: fields
    before = modules.get_all_modules()
    with pytest.raises(ValueError):
        modules.register_module(other)
    assert modules.get_all_modules() == before


def test_one_custom_module_through_the_real_setup_endpoints(env, installed):
    info = env.client.get("/lamb/v1/lti/setup/info", params={"token":"t"}).json()
    assert installed.name in info["org_modules"]["3"]
    assert info["modules_fields"]["fixture"][1]["options"][1] == {"value":"more","label":"Further"}
    result = env.client.post("/lamb/v1/lti/configure", json={
        "token":"t","organization_id":"3","activity_type":"fixture","label":"Orbit",
        "level":"more","public_label":False, "description":"Unrelated assessment",
        "title":"From a separate module","pool_tokens":5000,"configured_by_email":"other",
    })
    assert result.status_code == 200 and result.json()["redirect_url"] == "https://lamb.x/synthetic"
    identifier, data = installed.received[0]
    assert identifier == 9 and data["assistant_ids"] == []
    assert data["label"] == "Orbit" and data["level"] == "more" and data["public_label"] is False
    assert data["activity_name"] == "Databases" and data["configured_by_email"] == "t@x.edu"
    assert not {"token","activity_type","pool_tokens","description","title"}.intersection(data)


@pytest.mark.parametrize("change", [
    {"organization_id":True},{"organization_id":1.1},{"organization_id":None},
    {"activity_type":[]},{"assistant_ids":"123"},{"assistant_ids":[False]},{"assistant_ids":[2.1]},
    {"assistant_ids":["-1"]},{"assistant_ids":[2**63]},{"level":"not-a-choice"},
    {"label":""},{"label":{}},{"level":None},{"public_label":"false"},{"chat_visibility_enabled":"no"},
])
def test_bad_setup_values_are_refused_before_any_activity_is_created(env, installed, change):
    result = env.client.post("/lamb/v1/lti/configure", json={
        "token":"t", "organization_id":3, "activity_type":"fixture", "level":"intro", "label":"ok", **change})
    assert result.status_code == 400
    assert installed.received == [] and env.calls == []


@pytest.mark.parametrize("value", [True,3.8,"3.8","five",2**63])
def test_pool_tokens_cannot_be_rounded_during_setup(env, value):
    result = env.client.post("/lamb/v1/lti/configure",json={
        "token":"t","organization_id":3,"activity_type":"llm_access","pool_tokens":value})
    assert result.status_code == 400 and not env.calls


def test_a_non_object_setup_is_a_request_error(env):
    for payload in ("[]", "{", "false"):
        result = env.client.post("/lamb/v1/lti/configure",content=payload,headers={"Content-Type":"application/json"})
        assert result.status_code == 400
    assert not env.calls


def test_only_group_submissions_keep_a_group_size(env):
    from lamb.modules.setup import module_options

    module = modules.get_module("file_evaluation")
    payload = {"submission_type": "group", "max_group_size": 5}
    assert module_options(module, payload)["max_group_size"] == 5
    payload["submission_type"] = "individual"
    assert "max_group_size" not in module_options(module, payload)


def test_an_unavailable_assistant_is_not_loaded_for_rubric_checks(env, monkeypatch):
    from lamb import lti_router

    monkeypatch.setattr(lti_router.db_manager, "get_assistant_by_id",
                        lambda _: pytest.fail("Rubric checks must follow the selection check"))
    response = env.client.post("/lamb/v1/lti/configure", json={
        "token": "t", "organization_id": 3, "activity_type": "file_evaluation",
        "assistant_ids": [77], "title": "Synthetic", "deadline": "2027-01-02T03:04",
    })
    assert response.status_code == 400
    assert "not available" in response.json()["detail"]
    assert env.calls == []
