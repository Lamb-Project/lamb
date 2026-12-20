"""Output contracts for stored organization settings, using invented values only."""
import copy
import json

import pytest

from creator_interface.organization_router import (
    export_org_config, sanitize_org_config, sanitize_organization, sanitize_organizations_list,
)


@pytest.mark.parametrize("configured", [True, False])
@pytest.mark.parametrize("view", ["settings", "detail", "list", "export"])
def test_settings_are_portable_without_the_school_credentials(view, configured):
    value = "synthetic-school-value" if configured else ""
    public = {"enabled": True, "models": ["tutor"], "default_model": "tutor"}
    provider = {
        **public, "API-Key": value, "secret_key": value,
        "headers": {"Authorization": value}, "credentials": {"access_key": value},
        "connections": [{"api_token": value, "client_secret": value, "password": value}],
    }
    settings = {"setups": {"default": {"providers": {"openai": provider}}},
                "signup_key": value, "external_service_keys": {"demo": value},
                "lti": {"consumer_key": value, "private_key": value}}
    school = {"name": "Example school", "config": settings}
    original = copy.deepcopy(school)
    if view == "settings":
        safe = sanitize_org_config(settings)
    elif view == "detail":
        safe = sanitize_organization(school)["config"]
    elif view == "list":
        first, second = sanitize_organizations_list([school, copy.deepcopy(school)])
        assert first == second and first["name"] == "Example school"
        safe = first["config"]
    else:
        safe = export_org_config(settings)

    assert school == original
    assert "synthetic-school-value" not in json.dumps(safe)
    selected = safe["setups"]["default"]["providers"]["openai"]
    if view == "export":
        assert selected == public
        assert "signup_key" not in safe and "signup_key_configured" not in safe
    else:
        assert selected == {**public, "API-Key_configured": configured,
                            "connections": [{"api_token_configured": configured}]}
        assert safe["signup_key_configured"] is configured
        assert "external_service_keys" not in safe and safe["lti"] == {}
