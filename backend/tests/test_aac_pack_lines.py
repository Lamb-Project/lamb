"""The LAMB build determines which guides every organization receives."""
import pytest

from lamb.aac.pack_loader import load_pack, settings_pack, parse_version
from lamb.aac.pack_build import check_installed
from lamb.aac.preferences import agent_settings, validate_settings


@pytest.mark.parametrize("old", [
    {}, {"pack_line": "stable"}, {"pack_line": "legacy-1", "pack_dev_mode": True},
    {"pack_line": "beta"}, {"pack_channel": "rc", "pack_version": "retired"}
])
def test_previous_choices_are_ignored_without_losing_other_preferences(old):
    stored = {**old, "language_fallbacks": {"eu": "es"}}
    settings = agent_settings({"setups": {"default": {"aac": stored}}})
    assert settings == {"language_fallbacks": {"eu": "es"}}
    assert validate_settings(settings, {})["language_fallbacks"] == settings["language_fallbacks"]
    assert stored == {**old, **settings}
    pack = load_pack()
    assert check_installed()["verified"] == [pack.version]
    view = settings_pack()
    assert view["version"] == pack.version and view["summary"] and "## What changed" in view["about"]


def test_versions_order_beta_before_rc_before_stable():
    assert parse_version("2.1-beta.11") < parse_version("2.1-rc.1") < parse_version("2.1")
    with pytest.raises(ValueError):
        parse_version("../pack")
