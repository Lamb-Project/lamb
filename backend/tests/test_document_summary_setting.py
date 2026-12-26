"""Only an administrator lets a model read the documents, and a new organization decides for itself."""
from lamb.library import summaries
from tests.test_admin_keys import place  # noqa: F401

ROUTE = "/creator/admin/org-admin/settings/document-summaries"
FAST = {"setups": {"default": {"small_fast_model": {"provider": "openai", "model": "fast"},
                               "providers": {"openai": {"api_key": "private-key", "base_url": "http://model.invalid"}}}}}


def test_the_setting(place):  # noqa: F811
    db, home = place["db"], place["orgs"]["home"]
    db.update_organization_config(home, FAST)

    def ask(who, method="GET", **body):
        return place["client"].request(method, ROUTE, headers=place["people"][who][1], **({"json": body} if body else {}))

    seen = ask("orgadmin")
    assert seen.json() == {"enabled": False, "service": {"provider": "openai", "model": "fast", "ready": True}}
    assert ask("member").status_code == ask("member", "PUT", enabled=True).status_code == 403
    assert ask("orgadmin", "PUT", enabled=True).json()["enabled"] is True
    assert summaries.service(str(home))["model"] == "fast"
    assert summaries.service(str(place["orgs"]["other"])) is None
    assert db.get_organization_by_id(home)["config"]["setups"]["default"]["providers"] == FAST["setups"]["default"]["providers"]
    assert ask("orgadmin", "PUT", enabled=False).json()["enabled"] is False


def test_a_new_organization_does_not_inherit_it(place):  # noqa: F811
    db = place["db"]
    system = db.get_organization_by_slug("lamb")
    config = {**system["config"], "setups": {"default": {"library": {"document_summaries": True}}}}
    db.update_organization_config(system["id"], config)
    try:
        assert db.get_system_org_config_as_baseline()["setups"]["default"]["library"] == {}
    finally:
        db.update_organization_config(system["id"], system["config"])
