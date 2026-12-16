"""Promotion verifies the exact frozen candidate and leaves a usable tree on failures."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from lamb.aac import pack_build
from lamb.aac.pack_loader import installed_lines, load_pack, WORKSPACE
from tests.test_aac_pack_lines import V1, V2, V3, packs


def snapshot(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            for p in root.rglob("*")}


def prepare(root, target):
    pack_build.start(V1, root)
    rc = pack_build.promote("rc", root)["rc"]
    # Leave an independent clean workspace when checking a bad frozen candidate.
    if target == "stable":
        pack_build.start(V2, root)
        return root / "releases" / WORKSPACE / rc
    pack_build.bump(root)
    return root / WORKSPACE


def break_content(path, damage):
    if damage == "hash":
        with (path / "compass.md").open("a") as out:
            out.write("\nchanged without updating the manifest\n")
        return
    if damage == "routing":
        file = path / "routing.yaml"
        routes = json.loads(file.read_text())
        routes["BOOTSTRAP"].append("fictional.command")
        file.write_text(json.dumps(routes))
    elif damage == "reference":
        file = next((path / "skills").glob("*.md"))
        file.write_text(file.read_text() + "\nlamb docs read nowhere --section missing\n")
    else:
        file = path / "capability-catalog.json"
        catalog = json.loads(file.read_text())
        catalog[next(iter(pack_build.processor_catalog()))] = ["stale"]
        file.write_text(json.dumps(catalog))
    # A correct fingerprint alone does not guarantee a usable pack.
    manifest = path / "manifest.yaml"
    data = json.loads(manifest.read_text())
    data["hashes"] = pack_build.content_hashes(path)
    manifest.write_text(json.dumps(data))


@pytest.mark.parametrize("target", ["rc", "stable"])
@pytest.mark.parametrize("damage,reason", [
    ("hash", "content changed"), ("routing", "unknown command"),
    ("reference", "Unknown documentation anchor"), ("catalog", "catalogue differs")])
def test_candidate_must_pass_before_publishing(packs, target, damage, reason):
    candidate = prepare(packs, target)
    break_content(candidate, damage)
    before = snapshot(packs)
    with pytest.raises(ValueError, match=reason):
        pack_build.promote(target, packs)
    assert snapshot(packs) == before
    assert load_pack(root=packs).version == installed_lines(packs)["stable"]


def test_cli_checks_the_candidate_not_just_the_workspace(packs):
    break_content(prepare(packs, "stable"), "routing")
    before = snapshot(packs)
    cli = subprocess.run([sys.executable, "-m", "lamb.aac.pack_build", "--promote", "stable"],
                         text=True, capture_output=True)
    assert cli.returncode != 0 and "unknown command" in cli.stderr
    assert snapshot(packs) == before


@pytest.mark.parametrize("target,fail_at", [
    ("rc", 1), ("rc", 2), ("rc", 3), ("stable", 1), ("stable", 2), ("stable", 3), ("stable", 4)])
def test_every_publication_rename_can_fail_without_losing_the_previous_tree(packs, target, fail_at, monkeypatch):
    # Fill both legacy slots so that stable retires both an old pack and the RC.
    if target == "stable":
        for version in (V1, V2):
            pack_build.start(version, packs)
            pack_build.promote("rc", packs)
            pack_build.promote("stable", packs)
        pack_build.start(V3, packs)
        pack_build.promote("rc", packs)
    else:
        prepare(packs, target)
    before = snapshot(packs)
    old = installed_lines(packs)
    original = Path.replace
    calls = []

    def interrupted(source, dest):
        calls.append((source, dest))
        # At every transition there must be a working default and all named releases.
        for version in installed_lines(packs).values():
            if version:
                assert load_pack(version=version, root=packs).version == version
        if len(calls) == fail_at:
            raise OSError("simulated publication failure")
        return original(source, dest)

    monkeypatch.setattr(Path, "replace", interrupted)
    with pytest.raises(OSError, match="simulated publication failure"):
        pack_build.promote(target, packs)
    assert snapshot(packs) == before
    assert pack_build.check_installed(packs)["lines"] == old


def test_second_promotion_cannot_touch_a_staging_area(packs):
    prepare(packs, "stable")
    scratch = packs / ".pack-promotion"
    scratch.mkdir()
    (scratch / "previous").write_text("another promotion")
    before = snapshot(packs)
    with pytest.raises(FileExistsError):
        pack_build.promote("stable", packs)
    assert snapshot(packs) == before


def test_successful_cli_switch_uses_the_frozen_copy_and_keeps_a_newer_beta(packs):
    candidate = prepare(packs, "stable")
    with (packs / WORKSPACE / "compass.md").open("a") as out:
        out.write("\nEditing has continued.\n")
    pack_build.rehash(packs)
    command = [sys.executable, "-m", "lamb.aac.pack_build", "--promote", "stable"]
    content = (candidate / "compass.md").read_text()
    report = json.loads(subprocess.check_output(command, text=True))
    assert report["promoted"] == report["lines"]["stable"] == V1
    assert report["lines"]["beta"] == V2+"-beta.1"
    assert report["lines"]["rc"] is None
    assert load_pack(root=packs).text("compass.md") == content
    assert not (packs / ".pack-promotion").exists()


def test_if_restoring_a_retired_pack_also_fails_keep_the_backup_and_a_working_default(packs, monkeypatch):
    # Promote once to fill the second legacy slot before the tested promotion.
    for version in (V1, V2):
        pack_build.start(version, packs)
        pack_build.promote("rc", packs)
        pack_build.promote("stable", packs)
    pack_build.start(V3, packs)
    pack_build.promote("rc", packs)
    original = Path.replace
    calls = []

    def interrupted(source, dest):
        calls.append((source, dest))
        if len(calls) in (4, 5):
            raise OSError("the disk refused both moves")
        return original(source, dest)

    monkeypatch.setattr(Path, "replace", interrupted)
    with pytest.raises(RuntimeError, match="Recovery files"):
        pack_build.promote("stable", packs)
    saved = packs / ".pack-promotion"
    assert (saved / "original.yaml").is_file()
    assert len(list((saved / "previous").iterdir())) == 1
    assert load_pack(root=packs).version == V3
    for version in installed_lines(packs).values():
        if version:
            assert load_pack(version=version, root=packs).version == version
