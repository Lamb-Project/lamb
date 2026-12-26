"""Only an administrator chooses who may see the figures, and a new organization decides for itself."""
from lamb.knowledge import embeddings
from lamb.library import figure_descriptions
from tests.test_admin_keys import place  # noqa: F401

ROUTE = "/creator/admin/org-admin/settings/figure-descriptions"
PROVIDERS = {"openai": {"api_key": "private-key", "base_url": "http://model.invalid", "models": ["eyes", "words"]}}


def test_the_setting(place, monkeypatch):  # noqa: F811
    db, home = place["db"], place["orgs"]["home"]
    db.update_organization_config(home, {"setups": {"default": {"library": {"document_summaries": True}, "providers": PROVIDERS}}})
    tried = []

    async def check(organization, provider, model):
        tried.append((organization["id"], provider, model))
        if model != "eyes":
            raise embeddings.EmbeddingError("no_pictures")

    monkeypatch.setattr(figure_descriptions, "check", check)

    def ask(who, method="GET", **body):
        return place["client"].request(method, ROUTE, headers=place["people"][who][1], **({"json": body} if body else {}))

    assert ask("orgadmin").json() == {"chosen": None, "providers": {"openai": ["eyes", "words"]}}
    assert ask("member").status_code == ask("member", "PUT", provider="openai", model="eyes").status_code == 403
    assert not tried
    refused = ask("orgadmin", "PUT", provider="openai", model="words")
    assert (refused.status_code, refused.json()["detail"]) == (422, "no_pictures")
    assert ask("orgadmin", "PUT", provider="openai", model=" ").status_code == 422
    assert ask("orgadmin", "PUT", provider="other", model="eyes").status_code == 422
    assert figure_descriptions.service_of(str(home)) is None
    assert ask("orgadmin", "PUT", provider="openai", model=" eyes ").json()["chosen"] == {
        "provider": "openai", "model": "eyes", "ready": True}
    assert tried[-1] == (home, "openai", "eyes")
    saved = db.get_organization_by_id(home)["config"]["setups"]["default"]
    assert saved["library"] == {"document_summaries": True, "figure_descriptions": {"provider": "openai", "model": "eyes"}}
    assert saved["providers"] == PROVIDERS
    assert figure_descriptions.service_of(str(place["orgs"]["other"])) is None
    assert ask("orgadmin", "PUT", provider="").json()["chosen"] is None


def test_a_new_organization_does_not_inherit_it(place):  # noqa: F811
    db = place["db"]
    system = db.get_organization_by_slug("lamb")
    setup = {"library": {"figure_descriptions": {"provider": "openai", "model": "eyes"}}}
    db.update_organization_config(system["id"], {**system["config"], "setups": {"default": setup}})
    try:
        assert db.get_system_org_config_as_baseline()["setups"]["default"]["library"] == {}
    finally:
        db.update_organization_config(system["id"], system["config"])
