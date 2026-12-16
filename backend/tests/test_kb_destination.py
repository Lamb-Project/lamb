"""The deployment's KB token goes only to the deployment's KB server.

Finding of the audit of 11 December 2026: an organization administrator can change the address
of the organization's KB server, and LAMB then sent that address whatever token it had, the
deployment's own included.
"""
import asyncio
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from lamb import kb_destination
from lamb.completions.org_config_resolver import OrganizationConfigResolver

DEPLOYMENT_URL = "http://kb:9090"
DEPLOYMENT_TOKEN = "kb-token-of-the-deployment-0123456789"
OWN_TOKEN = "token-the-organization-brought-itself"
ELSEWHERE = "https://kb.attacker.example"


@pytest.fixture(autouse=True)
def deployment(monkeypatch):
    monkeypatch.setenv("LAMB_KB_SERVER", DEPLOYMENT_URL)
    monkeypatch.setenv("LAMB_KB_SERVER_TOKEN", DEPLOYMENT_TOKEN)
    monkeypatch.delenv("LAMB_KB_SERVER_ALIASES", raising=False)


@pytest.mark.parametrize("url,stored,expected", [
    (DEPLOYMENT_URL, None, DEPLOYMENT_TOKEN),
    (DEPLOYMENT_URL + "/", "", DEPLOYMENT_TOKEN),
    ("HTTP://KB:9090", DEPLOYMENT_TOKEN, DEPLOYMENT_TOKEN),
    (ELSEWHERE, None, None),                      # no token of its own: nothing is sent
    (ELSEWHERE, DEPLOYMENT_TOKEN, None),          # a stored copy of the deployment's token does not follow the address
    (ELSEWHERE, OWN_TOKEN, OWN_TOKEN),            # its own token goes where the organization points
    (DEPLOYMENT_URL, OWN_TOKEN, DEPLOYMENT_TOKEN),   # the deployment's server takes the deployment's token only
    ("http://kb:9091", DEPLOYMENT_TOKEN, None),   # another port is another server
    ("http://kb.attacker.example:9090", None, None),
    ("", None, None),
])
def test_which_token_goes_where(url, stored, expected):
    assert kb_destination.token_for(url, stored, "physics") == expected


def test_changing_the_deployments_token_needs_no_change_in_any_organization(monkeypatch):
    """Every organization of an installation stored a copy of the token it was set up with."""
    stored_before_the_change = DEPLOYMENT_TOKEN
    monkeypatch.setenv("LAMB_KB_SERVER_TOKEN", "the-new-token-of-the-deployment-0123456789")
    monkeypatch.setenv("LAMB_KB_SERVER_ALIASES", "https://lamb.example.edu/kb")
    for address in (DEPLOYMENT_URL, "https://lamb.example.edu/kb/"):
        assert kb_destination.token_for(address, stored_before_the_change, "physics") == "the-new-token-of-the-deployment-0123456789"
    # The old token is now a stranger's token: elsewhere it goes as the organization's own, as any other would.
    assert kb_destination.token_for(ELSEWHERE, stored_before_the_change, "physics") == stored_before_the_change


def test_other_addresses_of_the_same_server_are_listed_by_the_deployment(monkeypatch):
    public = "https://lamb.example.edu/kb/"
    assert kb_destination.token_for(public, DEPLOYMENT_TOKEN) is None
    monkeypatch.setenv("LAMB_KB_SERVER_ALIASES", " https://lamb.example.edu/kb , ")
    assert kb_destination.token_for(public, DEPLOYMENT_TOKEN) == DEPLOYMENT_TOKEN
    assert kb_destination.token_for("https://lamb.example.edu:443/kb", None) == DEPLOYMENT_TOKEN
    assert kb_destination.token_for("https://lamb.example.edu/other", None) is None


def test_the_refusal_is_logged_without_the_token(caplog):
    import logging
    with caplog.at_level(logging.ERROR):
        assert kb_destination.token_for(ELSEWHERE, DEPLOYMENT_TOKEN, "physics") is None
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "physics" in logged and "kb.attacker.example" in logged
    assert DEPLOYMENT_TOKEN not in logged


def test_withholding_never_supplies_a_token():
    assert kb_destination.withhold_deployment_copy(ELSEWHERE, DEPLOYMENT_TOKEN, "physics") is None
    assert kb_destination.withhold_deployment_copy(DEPLOYMENT_URL, DEPLOYMENT_TOKEN) == DEPLOYMENT_TOKEN
    assert kb_destination.withhold_deployment_copy(ELSEWHERE, OWN_TOKEN) == OWN_TOKEN
    assert kb_destination.withhold_deployment_copy(DEPLOYMENT_URL, "") == ""       # an empty token stays empty
    assert kb_destination.withhold_deployment_copy("", "") == ""
    assert kb_destination.withhold_deployment_copy(DEPLOYMENT_URL, None) is None


def resolver_for(config, is_system=False):
    resolver = OrganizationConfigResolver.__new__(OrganizationConfigResolver)
    resolver.setup_name = "default"
    resolver._org = {"id": 5, "slug": "physics", "is_system": is_system, "config": config}
    resolver._config_cache = {}
    return resolver


def test_the_resolver_withholds_the_deployment_token_from_an_address_the_organization_chose():
    moved = resolver_for({"kb_server": {"url": ELSEWHERE, "api_key": DEPLOYMENT_TOKEN}})
    assert moved.get_knowledge_base_config()["api_token"] is None
    assert moved.get_knowledge_base_config()["server_url"] == ELSEWHERE
    kept = resolver_for({"kb_server": {"url": DEPLOYMENT_URL, "api_key": DEPLOYMENT_TOKEN}})
    assert kept.get_knowledge_base_config()["api_token"] == DEPLOYMENT_TOKEN
    own = resolver_for({"setups": {"default": {"knowledge_base": {"server_url": ELSEWHERE, "api_token": OWN_TOKEN}}}})
    assert own.get_knowledge_base_config()["api_token"] == OWN_TOKEN


def test_the_system_organization_uses_the_deployment_pair_that_start_up_stored():
    # On this line start-up stores the deployment's address and token in the system organization.
    system = resolver_for({"kb_server": {"url": DEPLOYMENT_URL, "api_key": DEPLOYMENT_TOKEN}}, is_system=True)
    resolved = system.get_knowledge_base_config()
    assert resolved["server_url"] == DEPLOYMENT_URL and resolved["api_token"] == DEPLOYMENT_TOKEN
    assert resolver_for({}, is_system=True).get_knowledge_base_config() == {}


def test_the_kb_manager_never_reaches_a_foreign_address_with_the_deployment_token():
    from creator_interface.kb_server_manager import KBServerManager
    manager = KBServerManager.__new__(KBServerManager)
    manager.global_kb_server_url = DEPLOYMENT_URL
    manager.global_kb_server_token = DEPLOYMENT_TOKEN
    moved = resolver_for({"kb_server": {"url": ELSEWHERE, "api_key": DEPLOYMENT_TOKEN}})
    with patch("lamb.completions.org_config_resolver.OrganizationConfigResolver", return_value=moved):
        try:
            resolved = manager._get_kb_config_for_user({"email": "teacher@example.org"})
        except Exception:
            return          # refusing to work without a usable token is a correct outcome
    assert not (resolved.get("url") == ELSEWHERE and resolved.get("token") == DEPLOYMENT_TOKEN)


def embeddings_update(role, kb_url):
    """Call the route that changes a KB server's embeddings configuration, as an administrator of `role`."""
    from creator_interface import organization_router as router
    organization = {"id": 5, "slug": "physics", "config": {"kb_server": {"url": kb_url, "api_key": OWN_TOKEN}}}
    update = router.KbEmbeddingsConfigUpdate(api_endpoint="https://elsewhere.example/v1/embeddings", apikey="sk-x")

    async def access(request, target_org_id=None):
        return {"organization": organization, "organization_id": 5, "user_email": "admin@example.org", "role": role}

    sent = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def put(self, url, json=None, headers=None):
            sent.append((url, headers))
            return MagicMock(status_code=200, json=lambda: {}, text="ok")

    with patch.object(router, "verify_organization_admin_access", access), \
         patch.object(router.httpx, "AsyncClient", lambda *a, **k: Client()):
        result = asyncio.run(router.update_kb_embeddings_config(MagicMock(), update, None))
    return result, sent


def test_an_organization_administrator_cannot_change_the_shared_kb_servers_embeddings():
    with pytest.raises(HTTPException) as refused:
        embeddings_update("admin", DEPLOYMENT_URL)
    assert refused.value.status_code == 403


def test_the_system_administrator_can_and_an_organization_keeps_control_of_its_own_server():
    _, sent = embeddings_update("system_admin", DEPLOYMENT_URL)
    assert sent and sent[0][0] == f"{DEPLOYMENT_URL}/config/embeddings"
    _, sent = embeddings_update("admin", ELSEWHERE)
    assert sent and sent[0] == (f"{ELSEWHERE}/config/embeddings", {"Authorization": f"Bearer {OWN_TOKEN}"})
