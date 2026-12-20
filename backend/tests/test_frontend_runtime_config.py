"""The active Creator settings must win over examples in the deployed template."""
import json
from pathlib import Path
import runpy

import pytest

import config

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "frontend/svelte-app/static/config.js.sample"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("LAMB_FRONTEND_BUILD_PATH", str(tmp_path))
    monkeypatch.setattr(config, "LAMB_FRONTEND_BASE_URL", "/teaching/creator")
    monkeypatch.setattr(config, "LAMB_FRONTEND_LAMB_SERVER", "https://school.invalid/teaching")
    monkeypatch.setattr(config, "LAMB_ENABLE_DEBUG", False)
    monkeypatch.setattr(config, "LAMB_ENABLE_LIBRARIES", True)
    functions = runpy.run_path(str(ROOT / "backend/docker-entrypoint.py"))
    return tmp_path / "config.js", functions["patch_frontend_config"]


def test_built_creator_template_uses_the_configured_path(settings):
    path, patch = settings
    original = SAMPLE.read_text()
    path.write_text(original)
    patch()
    text = path.read_text()
    assert 'baseUrl: "/teaching/creator"' in text
    assert "baseUrl: '/creator'" not in text
    assert 'lambServer: "https://school.invalid/teaching"' in text
    assert "enableLibraries: true" in text
    assert "enableDebugMode: false" in text
    def comments(data):
        return [line for line in data.splitlines() if line.strip().startswith("//")]

    assert comments(text) == comments(original)
    patch()
    assert path.read_text() == text


def test_only_active_properties_are_changed(settings):
    path, patch = settings
    template = """// enableLibraries: false
/* Example
baseUrl: '/ignored'
*/
window.LAMB_CONFIG = {
  alternatebaseUrl: '/other',
  note: "baseUrl: '/example'",
  api: { 'baseUrl': '/old', "lambServer": "https://example.invalid" },
  features: { enableDebugMode: true, 'enableLibraries': false }
};"""
    path.write_text(template)
    patch()
    expected = template.replace("'/old'", '"/teaching/creator"').replace(
        "https://example.invalid", "https://school.invalid/teaching"
    ).replace("enableDebugMode: true", "enableDebugMode: false").replace(
        "'enableLibraries': false", "'enableLibraries': true"
    )
    assert path.read_text() == expected


def test_generated_config_can_be_reused(settings, monkeypatch):
    path, patch = settings
    patch()
    for target in ('/a"quote/creator', '/other/creator'):
        monkeypatch.setattr(config, "LAMB_FRONTEND_BASE_URL", target)
        patch()
        content = path.read_text().removeprefix("window.LAMB_CONFIG = ").rstrip(";\n")
        data = json.loads(content)
        assert data["api"] == {"baseUrl": target, "lambServer": "https://school.invalid/teaching"}
        assert data["features"] == {"enableDebugMode": False, "enableLibraries": True}


def test_unset_server_follows_the_prefix_and_explicit_empty_is_same_origin(settings, monkeypatch):
    path, patch = settings
    path.write_text(SAMPLE.read_text())
    for target, literal in (
        (None, "null"), ("", '""'),
        ("https://classes.invalid/co", '"https://classes.invalid/co"'), (None, "null"),
    ):
        monkeypatch.setattr(config, "LAMB_FRONTEND_LAMB_SERVER", target)
        patch()
        assert 'baseUrl: "/teaching/creator"' in path.read_text()
        assert f"lambServer: {literal}" in path.read_text()
