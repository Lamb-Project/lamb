"""The offline utility protects a native school, including installations with no Open WebUI."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

TOOL = Path(__file__).resolve().parents[1] / "scripts" / "snapshot_student_chat.py"
VOLUMES = ("lamb", "lamb-static", "kb-data", "kb-static", "library-manager-data")


def run(*args, success=True):
    result = subprocess.run([sys.executable, TOOL, *args], capture_output=True, timeout=30, text=True)
    assert (result.returncode == 0) is success, result.stderr
    return json.loads(result.stdout) if success else result.stderr


@pytest.fixture
def native(tmp_path):
    root = tmp_path / "source"
    for volume in VOLUMES:
        folder = root / volume
        folder.mkdir(parents=True)
        if volume != "kb-static":
            (folder / "test file").write_text(f"Test data in {volume}")
    with closing(sqlite3.connect(root / "lamb" / "lamb_v4.db")) as db, db:
        db.execute("CREATE TABLE sample (question TEXT)")
        db.execute("INSERT INTO sample VALUES ('First question')")
    return root


def test_native_snapshot_recovers_the_last_question_and_every_store(tmp_path, native):
    backup, restored = tmp_path / "backup", tmp_path / "restored"
    with closing(sqlite3.connect(native / "lamb" / "lamb_v4.db")) as db:
        db.execute("PRAGMA journal_mode=wal")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("INSERT INTO sample VALUES ('Last question')")
        db.commit()
        counts = run("backup", "--native-root", native, backup)
        assert set(counts) == set(VOLUMES) and counts["kb-static"] == 0
    assert "question" not in (backup / "manifest.json").read_text()
    assert run("verify", backup) == run("restore", backup, restored) == counts
    for volume in VOLUMES:
        assert (restored / volume).is_dir()
        if volume != "kb-static":
            assert (restored / volume / "test file").read_text() == f"Test data in {volume}"
    with closing(sqlite3.connect(restored / "lamb" / "lamb_v4.db")) as recovered:
        assert recovered.execute("SELECT * FROM sample").fetchall() == [("First question",), ("Last question",)]
    run("restore", backup, native, success=False)


def test_a_school_that_never_had_the_old_kb_server(tmp_path, native):
    run("backup", "--native-root", native, "--without-old-kb", tmp_path / "wrong", success=False)
    for name in ("kb-data", "kb-static"):
        (native / name).rename(tmp_path / name)
    run("backup", "--native-root", native, tmp_path / "unsaid", success=False)
    backup = tmp_path / "backup"
    counts = run("backup", "--native-root", native, "--without-old-kb", backup)
    assert set(counts) == {"lamb", "lamb-static", "library-manager-data"}
    assert run("verify", backup) == run("restore", backup, tmp_path / "restored") == counts
    (tmp_path / "kb-data").rename(backup / "kb-data")
    run("verify", backup, success=False)


@pytest.mark.parametrize("reason", ["changed", "missing", "foreign", "manifest", "extra"])
def test_verify_rejects_an_incomplete_native_copy_before_restore(native, tmp_path, reason):
    backup = tmp_path / "backup"
    run("backup", "--native-root", native, backup)
    if reason == "changed":
        (backup / "lamb-static/test file").write_text("Edited after backup")
    if reason == "missing":
        (backup / "kb-static").rename(tmp_path / "elsewhere")
    if reason == "extra":
        (backup / "kb-static/extra").write_text("New file")
    if reason == "foreign":
        (backup / "kb-static/link").symlink_to(native / "kb-data/test file")
    if reason == "manifest":
        manifest = backup / "manifest.json"
        data = json.loads(manifest.read_text())
        data["stores"].pop("library-manager-data")
        manifest.write_text(json.dumps(data))
    run("verify", backup, success=False)
    run("restore", backup, tmp_path / "recovered", success=False)
    assert not (tmp_path / "recovered").exists()


def test_unreadable_directory_does_not_count_as_an_empty_store(native, tmp_path, monkeypatch):
    from scripts import snapshot_student_chat as snapshot
    blocked = native / "kb-data" / "files"
    blocked.mkdir()
    (blocked / "question.txt").write_text("The last question")
    scan = os.scandir

    def unreadable(path):
        if not isinstance(path, int) and Path(path) == blocked:
            raise PermissionError("Unreadable school directory")
        return scan(path)

    monkeypatch.setattr(os, "scandir", unreadable)
    with pytest.raises(PermissionError, match="Unreadable school directory"):
        snapshot.copy_store(native / "kb-data", tmp_path / "copy")


def test_neither_missing_webui_nor_missing_native_stores_are_silently_accepted(native, tmp_path):
    run("backup", "--lamb", native / "lamb", tmp_path / "missing-webui", success=False)
    run("backup", "--native-root", native, "--webui", native / "other", tmp_path / "mixed", success=False)
    (native / "library-manager-data").rename(tmp_path / "elsewhere")
    run("backup", "--native-root", native, tmp_path / "missing-library", success=False)
    assert not (tmp_path / "missing-library" / "manifest.json").exists()


@pytest.mark.parametrize("shutdown", ["clean", "abrupt"])
def test_wal_recovery_never_depends_on_writing_a_read_only_source(native, tmp_path, monkeypatch, shutdown):
    from scripts import snapshot_student_chat as snapshot
    source = native / "lamb" / "lamb_v4.db"
    subprocess.run([sys.executable, "-c", """
import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1])
assert c.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
c.execute("PRAGMA wal_autocheckpoint=0")
c.execute("INSERT INTO sample VALUES ('Last question')")
c.commit()
if sys.argv[2] == "abrupt":
    os._exit(0)
c.close()
""", str(source), shutdown], check=True, timeout=15)
    assert source.with_suffix(".db-wal").exists() == (shutdown == "abrupt")
    shared = source.with_suffix(".db-shm")
    if shared.exists():
        shared.rename(tmp_path / "old-index")
    before = {f.name: f.read_bytes() for f in source.parent.iterdir()}
    real_connect = sqlite3.connect

    def readonly(path, **kw):
        # Even a read-only SQLite connection may need new side files on a WAL store.
        if str(path).split("?")[0] in {source.resolve().as_uri(), str(source)}:
            raise sqlite3.OperationalError("Cannot create side files on the original volume")
        return real_connect(path, **kw)

    monkeypatch.setattr(snapshot.sqlite3, "connect", readonly)
    folder = tmp_path / "copy"
    files = snapshot.copy_store(source.parent, folder, source.name)
    assert set(files) == {"lamb_v4.db", "test file"}
    assert {f.name: f.read_bytes() for f in source.parent.iterdir()} == before
    with closing(real_connect(folder / source.name)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert db.execute("SELECT question FROM sample ORDER BY rowid").fetchall() == [
            ("First question",), ("Last question",),
        ]


def test_a_non_regular_wal_side_file_is_refused_before_copy(native, tmp_path):
    source = native / "lamb" / "lamb_v4.db"
    source.with_suffix(".db-wal").symlink_to(tmp_path / "missing")
    run("backup", "--native-root", native, tmp_path / "backup", success=False)
    assert not (tmp_path / "backup" / "manifest.json").exists()


def test_a_missing_database_cannot_be_replaced_by_an_empty_one(native, tmp_path):
    source = native / "lamb" / "lamb_v4.db"
    source.write_bytes(b"")
    run("backup", "--native-root", native, tmp_path / "backup", success=False)
    assert not (tmp_path / "backup" / "manifest.json").exists()


def legacy_site(native, *, prefix="T_", missing=False):
    with closing(sqlite3.connect(native / "lamb/lamb_v4.db")) as db, db:
        db.execute(f"CREATE TABLE {prefix}Creator_users (id INTEGER PRIMARY KEY)")
        db.execute(f"INSERT INTO {prefix}Creator_users VALUES (3)")
        db.execute(f"CREATE TABLE {prefix}lti_activities (id INTEGER PRIMARY KEY, activity_type TEXT)")
        db.execute(f"INSERT INTO {prefix}lti_activities VALUES (7, 'file_evaluation')")
        db.execute("""CREATE TABLE mod_file_eval_submissions (
                       id INTEGER PRIMARY KEY, activity_id INTEGER REFERENCES lti_activities(id),
                       answer TEXT)""")
        db.execute("INSERT INTO mod_file_eval_submissions VALUES (4, ?, 'Private answer')",
                   (42 if missing else 7,))


@pytest.mark.parametrize("reason", ["missing", "ambiguous", "other-school"])
def test_failed_preflight_preserves_the_snapshot_and_the_original_school(tmp_path, native, reason):
    legacy_site(native, missing=reason == "missing")
    if reason == "ambiguous":
        with closing(sqlite3.connect(native / "lamb/lamb_v4.db")) as db, db:
            db.execute("CREATE TABLE lti_activities (id INTEGER PRIMARY KEY)")
    prefix = "OTHER_" if reason == "other-school" else "T_"
    snapshot = tmp_path / "recovery"
    original = (native / "lamb/lamb_v4.db").read_bytes()
    why = run("backup", "--native-root", native, "--check-prefix", prefix, snapshot, success=False)
    assert "cannot upgrade" in why and "Private answer" not in why
    assert (native / "lamb/lamb_v4.db").read_bytes() == original
    assert (snapshot / "manifest.json").is_file()
    run("verify", snapshot)
    restored = tmp_path / "restored"
    run("restore", snapshot, restored)
    with closing(sqlite3.connect(restored / "lamb/lamb_v4.db")) as db:
        assert db.execute("SELECT answer FROM mod_file_eval_submissions").fetchall() == [("Private answer",)]
        assert db.execute("PRAGMA foreign_key_list(mod_file_eval_submissions)").fetchone()[2] == "lti_activities"


@pytest.mark.parametrize("prefix", ["", "T_", "school_"])
def test_deploy_accepts_standard_and_repairable_references_without_migrating_the_backup(tmp_path, native, prefix):
    legacy_site(native, prefix=prefix)
    snapshot = tmp_path / "original"
    run("backup", "--native-root", native, "--check-prefix", prefix, snapshot)
    with closing(sqlite3.connect(snapshot / "lamb/lamb_v4.db")) as db:
        assert db.execute("PRAGMA foreign_key_list(mod_file_eval_submissions)").fetchone()[2] == "lti_activities"
    run("verify", snapshot)


def test_wrong_school_prefix_is_detected_before_new_empty_accounts_are_created(tmp_path, native):
    with closing(sqlite3.connect(native / "lamb/lamb_v4.db")) as db, db:
        db.execute("CREATE TABLE course_Creator_users (id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO course_Creator_users VALUES (8)")
    detail = run("backup", "--native-root", native, "--check-prefix", "LAMB_", tmp_path / "copy", success=False)
    assert "cannot upgrade" in detail and "prefix" in detail


@pytest.mark.parametrize("reason", [
    "valid", "missing-activity", "other-kind", "unprefixed-orphan", "missing-upload",
    "wrong-group", "missing-grade-parent", "missing-submissions", "legacy-orphan-grade",
])
def test_preflight_checks_existing_grade_and_group_links_even_with_correct_table_names(tmp_path, native, reason):
    prefix = "" if reason == "unprefixed-orphan" else "T_"
    with closing(sqlite3.connect(native / "lamb/lamb_v4.db")) as db, db:
        events = prefix + "lti_activities"
        reference = "lti_activities" if reason == "legacy-orphan-grade" else events
        db.execute(f"CREATE TABLE {events} (id INTEGER PRIMARY KEY, activity_type TEXT)")
        db.execute(f"INSERT INTO {events} VALUES (7, ?), (8, 'file_evaluation')",
                   ("chat" if reason == "other-kind" else "file_evaluation",))
        if reason != "missing-submissions":
            db.execute(f"""CREATE TABLE mod_file_eval_submissions (
                id INTEGER PRIMARY KEY, activity_id INTEGER REFERENCES {reference}(id))""")
            db.execute("INSERT INTO mod_file_eval_submissions VALUES (4, ?)",
                       (42 if reason in ("missing-activity", "unprefixed-orphan") else 7,))
            db.execute(f"""CREATE TABLE mod_file_eval_student_submissions (
                id INTEGER PRIMARY KEY, activity_id INTEGER REFERENCES {reference}(id),
                file_submission_id INTEGER REFERENCES mod_file_eval_submissions(id))""")
            db.execute("INSERT INTO mod_file_eval_student_submissions VALUES (5, ?, ?)",
                       (8 if reason == "wrong-group" else 7, 42 if reason == "missing-upload" else 4))
        db.execute("""CREATE TABLE mod_file_eval_grades (
            file_submission_id INTEGER REFERENCES mod_file_eval_submissions(id), comment TEXT)""")
        db.execute("INSERT INTO mod_file_eval_grades VALUES (?, 'Private feedback')",
                   (42 if reason in ("missing-grade-parent", "legacy-orphan-grade") else 4,))
    snapshot = tmp_path / "copy"
    detail = run("backup", "--native-root", native, "--check-prefix", prefix, snapshot, success=reason == "valid")
    if reason != "valid":
        assert "cannot upgrade" in detail and "Private feedback" not in detail
    run("verify", snapshot)
    with closing(sqlite3.connect(snapshot / "lamb/lamb_v4.db")) as db:
        assert db.execute("SELECT comment FROM mod_file_eval_grades").fetchall() == [("Private feedback",)]
