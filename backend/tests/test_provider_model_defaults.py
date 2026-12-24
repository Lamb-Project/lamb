"""An organization admin can change one provider default without replacing the catalog."""

from copy import deepcopy
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest


@pytest.fixture
def school(monkeypatch):
    from creator_interface import organization_router as router

    original = {
        "setups": {
            "default": {
                "providers": {
                    "openai": {
                        "models": ["blue", "green"],
                        "default_model": "blue",
                        "api_key": "test-key",
                        "base_url": "https://models.example.invalid/v1",
                    },
                    "ollama": {
                        "enabled": False,
                        "models": ["local"],
                        "default_model": "local",
                        "context_windows": {"local": 32768},
                    },
                },
                "global_default_model": {"provider": "openai", "model": "blue"},
                "small_fast_model": {"provider": "openai", "model": "blue"},
            }
        },
        "assistant_defaults": {"connector": "openai", "llm": "blue", "system_prompt": "Ask why."},
        "features": {"sharing_enabled": True},
    }
    admin = AsyncMock(return_value={"organization_id": 13, "organization": {"config": deepcopy(original)}})
    saved = Mock(return_value=True)
    monkeypatch.setattr(router, "verify_organization_admin_access", admin)
    monkeypatch.setattr(router.db_manager, "update_organization_config", saved)
    app = FastAPI()
    app.include_router(router.router)
    client = TestClient(app, raise_server_exceptions=False)
    client.headers["Authorization"] = "Bearer fixture"

    def update(**payload):
        return client.put("/org-admin/settings/api", json=payload)

    return update, original, saved, admin


@pytest.mark.parametrize("extra", [
    {},
    {"selected_models": None},
    {"selected_models": {}},
    {"selected_models": {"ollama": ["local"]}},
])
@pytest.mark.parametrize("wanted, expected", [
    ("green", "green"),
    ("unknown", "blue"),
    ("", ""),
])
def test_one_provider_default_uses_its_saved_models(school, extra, wanted, expected):
    update, before, saved, admin = school
    response = update(default_models={"openai": wanted}, **extra)
    assert response.status_code == 200
    assert "test-key" not in response.text
    before["setups"]["default"]["providers"]["openai"]["default_model"] = expected
    admin.assert_awaited_once()
    saved.assert_called_once_with(13, before)


@pytest.mark.parametrize("models, expected", [
    (["green", "blue"], "blue"),
    (["green"], "green"),
    ([], ""),
])
def test_simultaneous_selection_still_repairs_a_removed_assistant_default(school, models, expected):
    update, before, saved, _ = school
    response = update(selected_models={"openai": models}, default_models={"openai": "blue"})
    assert response.status_code == 200
    before["setups"]["default"]["providers"]["openai"].update(models=models, default_model=expected)
    before["assistant_defaults"]["llm"] = expected
    saved.assert_called_once_with(13, before)


@pytest.mark.parametrize("configured, expected", [
    (None, "green"),
    ([], ""),
    (["blue", "green"], "green"),
])
def test_saved_catalog_distinguishes_discovery_and_an_empty_selection(school, configured, expected):
    update, before, saved, admin = school
    for config in (before, admin.return_value["organization"]["config"]):
        provider = config["setups"]["default"]["providers"]["openai"]
        if configured is None:
            del provider["models"]
        else:
            provider["models"] = configured
        del config["assistant_defaults"]
    assert update(default_models={"openai": "green"}).status_code == 200
    before["setups"]["default"]["providers"]["openai"]["default_model"] = expected
    saved.assert_called_once_with(13, before)


def test_an_unrelated_patch_preserves_all_model_settings(school):
    update, before, saved, _ = school
    response = update(ollama_context_windows={"local": 65536})
    assert response.status_code == 200
    before["setups"]["default"]["providers"]["ollama"]["context_windows"] = {"local": 65536}
    saved.assert_called_once_with(13, before)


def test_denied_organization_does_not_save_a_provider_default(school):
    update, _, saved, admin = school
    admin.side_effect = HTTPException(403, "Not an administrator")
    assert update(default_models={"openai": "green"}).status_code == 403
    saved.assert_not_called()


def test_save_failure_is_reported_once(school):
    update, _, saved, _ = school
    saved.return_value = False
    response = update(default_models={"openai": "green"})
    assert response.status_code == 500
    assert "test-key" not in response.text
    saved.assert_called_once()
