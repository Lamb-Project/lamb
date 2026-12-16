"""Access control for internal routes.

What used to open with the system bearer alone, with a secret borrowed from LTI, or with
anything at all, is gone or checks what it receives.
"""
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from unittest.mock import patch

import config
from lamb.completions import main as completions
from lamb.main import app as lamb_app

BEARER = {"Authorization": f"Bearer {config.LAMB_BEARER_TOKEN}"}


def mounted_paths(application):
    return {route.path for route in application.routes}


# --------------------------------------------------------------------------- what is no longer mounted

def test_pages_that_received_the_system_token_are_gone():
    paths = mounted_paths(lamb_app)
    for removed in ("/v1", "/v1/simple_lti", "/simple_lti/", "/simple_lti/launch", "/simple_lti/config"):
        assert removed not in paths
    assert not any(path.startswith("/simple_lti") for path in paths)


def test_only_the_signed_launch_is_left_on_the_per_assistant_router():
    per_assistant = {path for path in mounted_paths(lamb_app) if path.startswith("/v1/lti_users")}
    assert per_assistant == {"/v1/lti_users/lti"}


@pytest.mark.parametrize("method,path", [
    ("post", "/v1/lti_users/sign_in_lti_user"),
    ("post", "/v1/lti_users/lti_user/"),
    ("get", "/v1/lti_users/lti_user/someone@example.org"),
    ("get", "/v1/lti_users/lti_users/assistant/1"),
    ("get", "/v1/lti_users"),
    ("get", "/v1/simple_lti"),
    ("get", "/v1"),
])
def test_the_system_token_no_longer_reaches_the_removed_routes(method, path):
    client = TestClient(lamb_app)
    response = getattr(client, method)(path, headers=BEARER)
    assert response.status_code in (404, 405)


def test_the_mcp_routes_are_gone():
    """Deleted in December 2026: one shared secret plus a header naming the user is not authentication."""
    import importlib.util
    assert importlib.util.find_spec("lamb.mcp_router") is None
    assert not any("mcp" in path.lower() for path in mounted_paths(lamb_app))
    client = TestClient(lamb_app)
    for secret in (config.LAMB_BEARER_TOKEN, config.SIGNUP_SECRET_KEY, "lamb-lti-secret-key-2024"):
        for path in ("/v1/mcp/status", "/v1/mcp/prompts/list", "/v1/mcp/resources/list"):
            response = client.get(path, headers={"Authorization": f"Bearer {secret}", "X-User-Email": "teacher@example.org"})
            assert response.status_code == 404


# --------------------------------------------------------------------------- the completion route

@pytest.fixture
def completion():
    application = FastAPI()
    application.include_router(completions.router, prefix="/v1/completions")
    return TestClient(application)


def test_completion_route_refuses_any_bearer_that_is_not_a_key_of_lamb(completion):
    """Since the access design of 13 December 2026 the system token is refused here too (decision
    31): this route takes a key that names its assistants, like /v1/chat/completions."""
    with patch.object(completions, "get_assistant_details") as details:
        for wrong in ("anything", "", config.LAMB_BEARER_TOKEN, config.LAMB_BEARER_TOKEN + "x", config.SIGNUP_SECRET_KEY):
            response = completion.post("/v1/completions/?assistant=1", json={"messages": []},
                                       headers={"Authorization": f"Bearer {wrong}"})
            assert response.status_code in (401, 403), wrong
        assert completion.post("/v1/completions/?assistant=1", json={"messages": []}).status_code in (401, 403)
        details.assert_not_called()


def test_completion_route_runs_for_a_key_that_opens_the_assistant(completion):
    from tests.access_key_fixture import open_key
    from lamb import access_keys
    with patch.object(access_keys, "from_bearer", return_value=open_key()), \
         patch.object(completions, "get_assistant_details", side_effect=HTTPException(status_code=404, detail="no such assistant")) as details:
        response = completion.post("/v1/completions/?assistant=1", json={"messages": []}, headers={"Authorization": "Bearer lamb_ak_x"})
    details.assert_called_once_with(1)
    assert response.status_code == 404


# --------------------------------------------------------------------------- the second copy of the token check

def test_creator_api_does_not_offer_a_foreign_token_to_open_webui():
    from creator_interface import assistant_router
    with patch.object(assistant_router.db_manager, "get_creator_user_by_email") as lookup:
        assert assistant_router.get_creator_user_from_token("Bearer sk-an-open-webui-api-key") is None
        assert assistant_router.get_creator_user_from_token("Bearer not.a.lamb-token") is None
    lookup.assert_not_called()
