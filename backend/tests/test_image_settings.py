"""An organization image key is write-only. Saving other settings must preserve it."""
from copy import deepcopy

import pytest

from lamb.completions.org_config_resolver import OrganizationConfigResolver
from tests.test_admin_keys import place


ROUTE = "/creator/admin/org-admin/settings/images"
INERT = "synthetic-only-do-not-return"
SAVE = {"enabled": True, "models": ["first", "second"], "default_model": "second", "api_key": INERT}


@pytest.fixture
def org(place):
    db, oid = place["db"], place["orgs"]["home"]
    settings = db.get_organization_by_id(oid)["config"]
    other = {"api_key": "unrelated-setting", "enabled": False}
    initial = {"features": {"flag": True}, "setups": {"default": {"providers": {"openai": other}}}}
    assert db.update_organization_config(oid, deepcopy(initial))
    try:
        yield place
    finally:
        assert db.update_organization_config(oid, settings)


def call(org, who="orgadmin", value=None, target=True):
    query = {"org": org["slug"]} if target else {}
    response = org["client"].request("PUT" if value is not None else "GET", ROUTE,
                                     headers=org["people"][who][1], params=query, json=value)
    assert INERT not in response.text and "unrelated-setting" not in response.text
    return response


def stored(org):
    return OrganizationConfigResolver(org["people"]["member"][0]["email"]).get_provider_config("google")


def test_admin_keeps_replaces_disables_and_clears_the_secret(org):
    assert call(org, target=False).json() == {"enabled": False, "has_key": False, "models": [], "default_model": "", "allow_by_default": False}
    response = call(org, value={**SAVE, "models": ["first", " second ", "first"]})
    assert response.status_code == 200 and response.json() == {
        "enabled": True, "has_key": True, "models": ["first", "second"], "default_model": "second", "allow_by_default": False}
    assert stored(org)["api_key"] == INERT
    assert call(org, "system").json() == response.json()
    update = {**SAVE, "api_key": "", "default_model": "first"}
    assert call(org, "system", update).status_code == 200 and stored(org)["api_key"] == INERT
    replacement = INERT + "-changed"
    assert call(org, value={**update, "api_key": replacement}).status_code == 200
    assert stored(org)["api_key"] == replacement
    disabled = {**update, "enabled": False}
    assert call(org, value=disabled).json()["has_key"]
    assert stored(org)["enabled"] is False
    assert not call(org, value={**disabled, "clear_key": True}).json()["has_key"]
    assert stored(org)["api_key"] == ""
    cfg = org["db"].get_organization_by_id(org["orgs"]["home"])["config"]
    assert cfg["features"]["flag"]
    assert cfg["setups"]["default"]["providers"]["openai"]["api_key"] == "unrelated-setting"


@pytest.mark.parametrize("who", ["member", "stranger"])
def test_other_organization_and_ordinary_creator_are_refused(org, who):
    assert call(org, who).status_code == 403
    assert call(org, who, SAVE).status_code == 403
    assert not stored(org)


@pytest.mark.parametrize("invalid", [
    {"clear_key": True}, {"default_model": "missing"}, {"api_key": ""}, {"api_key": "bad key"},
    {"models": []}, {"models": ["two words"], "default_model": "two words"},
    {"enabled": "false"}, {"added": 1}
])
def test_bad_update_never_inserts_the_key(org, invalid):
    assert call(org, value={**SAVE, **invalid}).status_code == 422
    assert not stored(org)


def test_generic_organization_details_do_not_expose_keys(org):
    from creator_interface.organization_router import sanitize_org_config
    assert call(org, value=SAVE).status_code == 200
    config = org["db"].get_organization_by_id(org["orgs"]["home"])["config"]
    assert INERT not in str(sanitize_org_config(config))
