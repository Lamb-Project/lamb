"""Only the guide manifest changes on promotion. Git retains prior versions."""
import shutil

import pytest

from lamb.aac import pack_build as build
from lamb.aac.pack_loader import load_pack, packs_root, WORKSPACE


@pytest.fixture
def root(tmp_path):
    copy = tmp_path / "guides"
    shutil.copytree(packs_root(), copy)
    # A disposable development version, independent of the installed release stage.
    build.start("99.0", copy)
    return copy


@pytest.mark.parametrize("candidate", [False, True])
def test_first_promotion_with_no_previous_release(root, candidate):
    assert build.bump(root) == "99.0-beta.2"
    if candidate:
        assert build.promote("rc", root) == "99.0-rc.1"
    assert build.promote("stable", root) == "99.0"
    assert load_pack(root=root).version == "99.0"
    assert build.check_installed(root) == {"verified": ["99.0"]}
    assert not list((root / "releases").rglob("manifest.yaml"))
    assert build.start("99.1", root) == "99.1-beta.1"


def test_invalid_or_extra_guides_cannot_be_promoted(root):
    path = root / WORKSPACE
    before = (path / "manifest.yaml").read_bytes()
    (path / "persona.md").write_text("unreviewed")
    with pytest.raises(ValueError):
        build.promote("stable", root)
    assert (path / "manifest.yaml").read_bytes() == before


def test_failed_manifest_switch_preserves_current_guides(root, monkeypatch):
    def interrupted(*args):
        raise OSError("interrupted")

    monkeypatch.setattr(build.os, "replace", interrupted)
    with pytest.raises(OSError):
        build.promote("stable", root)
    assert load_pack(root=root).version == "99.0-beta.1"


def test_extra_installation_rejected(root):
    other = root / "releases/lamb-default/old"
    other.mkdir(parents=True)
    (other / "manifest.yaml").write_text("{}")
    with pytest.raises(ValueError, match="Only one"):
        build.check_installed(root)
