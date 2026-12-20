"""Start-up checks on secrets, the API schema in production, and sign-up keys.

The configuration module runs its checks when it is imported, so each case imports it in a
fresh interpreter with its own environment.
"""
import os
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from unittest.mock import patch

GOOD = {
    "LAMB_ENVIRONMENT": "production",
    "LAMB_JWT_SECRET": "5d1f0c9a7b3e4f6a8c2d0e1f3a5b7c9d1e3f5a7b9c0d2e4f6a8b0c1d3e5f7a9b",
    "LAMB_BEARER_TOKEN": "bearer-3f9a1c7e5b2d4f6a8c0e1b3d5f7a9c1e",
    "LAMB_KB_SERVER_TOKEN": "kb-9c1e3f5a7b9d0c2e4f6a8b0d1c3e5f7a",
    "LAMB_LIBRARY_TOKEN": "library-1b3d5f7a9c1e3f5a7b9d0c2e4f6a8b0d",
    "SIGNUP_SECRET_KEY": "signup-7a9c1e3f5a7b9d0c2e4f6a8b0d1c3e5f",
    "WEBUI_SECRET_KEY": "owi-2e4f6a8b0d1c3e5f7a9c1e3f5a7b9d0c2e4f6a8b",
}


def load(code="import config", **overrides):
    env = {key: value for key, value in os.environ.items()
           if key not in {"LAMB_ENVIRONMENT", "LAMB_JWT_SECRET", "LTI_SECRET", "LTI_GLOBAL_SECRET",
                          "WEBUI_SECRET_KEY", "WEBUI_JWT_SECRET_KEY"}}
    for key, value in overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)


def test_local_use_without_a_secret_gets_a_random_one_and_never_the_open_webui_secret():
    result = load("import config; print(len(config.LAMB_JWT_SECRET), config.LAMB_JWT_SECRET == 'shared-with-open-webui')",
                  WEBUI_SECRET_KEY="shared-with-open-webui")
    assert result.returncode == 0, result.stderr[-400:]
    assert result.stdout.split() == ["64", "False"]


def test_the_historical_default_is_replaced_in_local_use():
    result = load("import config; print(config.LAMB_JWT_SECRET == 't0p-s3cr3t')", LAMB_JWT_SECRET="t0p-s3cr3t")
    assert result.returncode == 0 and result.stdout.strip() == "False"


def test_an_unknown_environment_name_stops_the_start():
    result = load(LAMB_ENVIRONMENT="staging")
    assert result.returncode != 0 and "LAMB_ENVIRONMENT must be local or production" in result.stderr


def test_production_starts_with_strong_distinct_secrets():
    result = load("import config; print(config.LAMB_ENVIRONMENT)", **GOOD)
    assert result.returncode == 0, result.stderr[-400:]
    assert result.stdout.strip() == "production"


@pytest.mark.parametrize("change,message", [
    ({"LAMB_ADMIN_PASSWORD": "CHANGE_ME_strong_admin_password"}, "LAMB_ADMIN_PASSWORD"),
    ({"LAMB_ADMIN_PASSWORD": "e" * 73}, "LAMB_ADMIN_PASSWORD"),
    ({"LAMB_JWT_SECRET": None}, "strong LAMB_JWT_SECRET"),
    ({"LAMB_JWT_SECRET": "short"}, "strong LAMB_JWT_SECRET"),
    ({"LAMB_JWT_SECRET": "a" * 40}, "strong LAMB_JWT_SECRET"),
    ({"LAMB_JWT_SECRET": "change-me-" + "0123456789abcdef" * 2}, "strong LAMB_JWT_SECRET"),
    ({"WEBUI_SECRET_KEY": GOOD["LAMB_JWT_SECRET"]}, "must differ from WEBUI_SECRET_KEY"),
    ({"LTI_SECRET": GOOD["LAMB_JWT_SECRET"]}, "must differ from LTI_SECRET"),
    ({"LAMB_BEARER_TOKEN": GOOD["LAMB_JWT_SECRET"]}, "must differ from LAMB_BEARER_TOKEN"),
    ({"LAMB_KB_SERVER_TOKEN": GOOD["LAMB_BEARER_TOKEN"]}, "LAMB_BEARER_TOKEN must differ from LAMB_KB_SERVER_TOKEN"),
    ({"LAMB_BEARER_TOKEN": "0p3n-w3bu!"}, "LAMB_BEARER_TOKEN is an example value"),
    ({"LAMB_BEARER_TOKEN": "0p3n-w3bu!-wasabi"}, "LAMB_BEARER_TOKEN is an example value"),
    ({"SIGNUP_SECRET_KEY": "pepino-secret-key"}, "SIGNUP_SECRET_KEY is an example value"),
    ({"LTI_SECRET": "lamb-lti-secret-key-2024"}, "LTI_SECRET is an example value"),
    ({"LTI_GLOBAL_SECRET": "LAMB-LTI-SECRET-KEY-2024"}, "LTI_GLOBAL_SECRET is an example value"),
    ({"LAMB_KB_SERVER_TOKEN": "0p3n-w3bu!"}, "LAMB_KB_SERVER_TOKEN is an example value"),
])
def test_production_refuses_to_start(change, message):
    result = load(**{**GOOD, **change})
    assert result.returncode != 0
    assert message in result.stderr
    for value in GOOD.values():
        if len(value) > 20:
            assert value not in result.stderr       # the refusal names the variable, never its value


def test_the_api_schema_is_not_served_in_production():
    code = ("import main, lamb.main; "
            "print(main.app.openapi_url, main.app.docs_url, main.app.redoc_url, "
            "lamb.main.app.openapi_url, lamb.main.app.docs_url, lamb.main.app.redoc_url)")
    production = load(code, **GOOD)
    assert production.returncode == 0, production.stderr[-600:]
    assert production.stdout.split()[-6:] == ["None"] * 6
    local = load(code)
    assert local.returncode == 0, local.stderr[-600:]
    assert local.stdout.split()[-6:] == ["/openapi.json", "/docs", "/redoc", "/openapi.json", "/docs", "/redoc"]


# --------------------------------------------------------------------------- sign-up keys

@pytest.mark.parametrize("published", ["pepino-secret-key", "PEPINO-SECRET-KEY", "lamb-lti-secret-key-2024"])
def test_a_published_example_cannot_be_saved_as_a_signup_key(published):
    from lamb.database_manager import LambDatabaseManager
    valid, reason = LambDatabaseManager.validate_signup_key_format(None, published)
    assert not valid and "example value" in reason
    assert LambDatabaseManager.validate_signup_key_format(None, "physics-2026-autumn") == (True, "")


def test_signup_refuses_a_published_key_even_when_an_organization_still_holds_it():
    from creator_interface import main as creator_main
    application = FastAPI()
    application.include_router(creator_main.router)
    client = TestClient(application)
    form = {"email": "someone@example.org", "name": "Someone", "password": "a-password-0123"}
    with patch.object(creator_main.db_manager, "get_organization_by_signup_key",
                      return_value={"id": 1, "slug": "lamb", "name": "LAMB"}) as lookup, \
         patch.object(creator_main, "UserCreatorManager", side_effect=AssertionError("no account may be created")), \
         patch.object(creator_main, "SIGNUP_ENABLED", True), \
         patch.object(creator_main, "SIGNUP_SECRET_KEY", "pepino-secret-key"):
        for published in ("pepino-secret-key", " Pepino-Secret-Key ", "lamb-lti-secret-key-2024"):
            response = client.post("/signup", data={**form, "secret_key": published})
            assert response.status_code == 200
            assert response.json()["success"] is False
            assert "Invalid signup key" in response.json()["error"]
        lookup.assert_not_called()
