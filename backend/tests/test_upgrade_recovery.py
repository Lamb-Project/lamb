"""Restarting a school upgrade must preserve its audit trail and original version set."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from lamb.migrations import MigrationRunner


def school(tmp_path, *, journal="wal", pending=(46,)):
    path = tmp_path / "lamb_v4.db"
    db = SimpleNamespace(table_prefix="School_", db_path=str(path), get_connection=lambda: sqlite3.connect(path))
    runner = MigrationRunner(db)
    with closing(db.get_connection()) as conn, conn:
        assert conn.execute(f"PRAGMA journal_mode={journal}").fetchone()[0] == journal
        cursor = conn.cursor()
        runner._ensure_schema_version_table(cursor)
        for v in runner._defined_versions():
            if v not in pending:
                runner._record_version(cursor, v)
        conn.execute("CREATE TABLE School_organizations(id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO School_organizations VALUES (1)")
        conn.execute("CREATE TABLE School_Creator_users(id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO School_Creator_users VALUES (7)")
        conn.execute("""CREATE TABLE School_audit_log (
            id INTEGER PRIMARY KEY, organization_id INTEGER, actor_user_id INTEGER, action TEXT,
            target_type TEXT, target_id TEXT, details TEXT, created_at INTEGER)""")
        conn.execute("INSERT INTO School_audit_log VALUES (77,1,7,'archive','activity','3','{}',100)")
        conn.execute("CREATE INDEX idx_School_audit_log_org_date ON School_audit_log(organization_id, created_at)")
    return db


def state(db, *, upgraded):
    with closing(db.get_connection()) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        assert conn.execute("SELECT id, actor_user_id, action FROM School_audit_log").fetchall() == [(77, 7, "archive")]
        assert conn.execute("SELECT COUNT(*) FROM School_schema_version WHERE version=46").fetchone()[0] == int(upgraded)
        columns = {r[1] for r in conn.execute("PRAGMA table_info(School_audit_log)")}
        assert ("actor_lti_user_id" in columns) == upgraded
        assert not conn.execute("PRAGMA table_info(School_audit_log_v46)").fetchall()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_failed_version_record_rolls_back_ddl_and_restarts(tmp_path, monkeypatch, journal):
    db = school(tmp_path, journal=journal)
    runner = MigrationRunner(db)

    def interrupted(*args):
        raise RuntimeError("interrupted before recording version")

    monkeypatch.setattr(runner, "_record_version", interrupted)
    with pytest.raises(RuntimeError, match="interrupted before"):
        runner.apply_all()
    state(db, upgraded=False)
    MigrationRunner(db).apply_all()
    state(db, upgraded=True)


def test_two_workers_read_the_pending_set_after_obtaining_the_writer(tmp_path, monkeypatch):
    db = school(tmp_path)
    start = threading.Barrier(2)
    apply = MigrationRunner._migration_46
    calls = []

    def step(self, cursor):
        assert cursor.connection.in_transaction
        calls.append(46)
        return apply(self, cursor)

    step.__doc__ = apply.__doc__
    monkeypatch.setattr(MigrationRunner, "_migration_46", step)

    def run():
        start.wait(timeout=5)
        MigrationRunner(db).apply_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = [pool.submit(run) for _ in range(2)]
        a.result(timeout=10)
        b.result(timeout=10)
    assert calls == [46]
    state(db, upgraded=True)


def stranded_table(db):
    """Emulate an older run stopped just after SQLite committed the CREATE statement."""
    with closing(db.get_connection()) as conn, conn:
        sql = conn.cursor()

        def execute(query, *args):
            result = sql.execute(query, *args)
            if query.startswith("CREATE TABLE School_audit_log_v46"):
                conn.commit()
                raise RuntimeError("interrupted after DDL")
            return result

        cursor = SimpleNamespace(execute=execute, fetchone=sql.fetchone, fetchall=sql.fetchall)
        with pytest.raises(RuntimeError, match="interrupted after DDL"):
            MigrationRunner(db)._migration_46(cursor)


def test_an_empty_known_staging_table_can_finish_after_an_older_interruption(tmp_path):
    db = school(tmp_path)
    stranded_table(db)
    MigrationRunner(db).apply_all()
    state(db, upgraded=True)


@pytest.mark.parametrize("extra", [
    "INSERT INTO School_audit_log_v46 VALUES(99,1,7,'move','activity','2','{}',100,NULL)",
    "ALTER TABLE School_audit_log_v46 ADD COLUMN unrelated TEXT",
    "CREATE INDEX local_audit_copy ON School_audit_log_v46(target_id)",
])
def test_unrecognized_or_nonempty_staging_tables_remain_for_review(tmp_path, extra):
    db = school(tmp_path)
    stranded_table(db)
    with closing(db.get_connection()) as conn, conn:
        conn.execute(extra)
        saved = list(conn.iterdump())
    with pytest.raises(RuntimeError, match="Review the existing audit_log_v46"):
        MigrationRunner(db).apply_all()
    with closing(db.get_connection()) as conn:
        assert list(conn.iterdump()) == saved


@pytest.mark.parametrize("pending", [(), (19,)])
def test_missing_creator_passwords_are_counted_even_if_19_was_recorded(tmp_path, monkeypatch, pending):
    from unittest.mock import Mock
    from lamb import migrations

    db = school(tmp_path, pending=pending)
    with closing(db.get_connection()) as conn, conn:
        for column in ["enabled INTEGER", "auth_provider TEXT", "user_type TEXT", "password_hash TEXT"]:
            conn.execute(f"ALTER TABLE School_Creator_users ADD COLUMN {column}")
        data = [(1, "password", "creator", None), (1, "password", "creator", ""),
                (1, "password", "creator", "fixture-present"), (0, "password", "creator", None),
                (1, "lti_creator", "creator", None), (1, "team", "creator", None),
                (1, "password", "end_user", None)]
        conn.executemany("INSERT INTO School_Creator_users(enabled, auth_provider, user_type, password_hash) "
                         "VALUES (?,?,?,?)", data)
    warning = Mock()
    monkeypatch.setattr(migrations.logger, "warning", warning)
    MigrationRunner(db).apply_all()
    accounts = [call.args for call in warning.call_args_list if "Creator password accounts" in call.args[0]]
    assert len(accounts) == 1 and accounts[0][1:] == (2,)
    assert "fixture-present" not in repr(warning.call_args_list)
    with closing(db.get_connection()) as conn, conn:
        assert conn.execute("SELECT enabled, auth_provider, user_type, password_hash FROM School_Creator_users "
                            "WHERE enabled IS NOT NULL ORDER BY id").fetchall() == data
        conn.execute("UPDATE School_Creator_users SET enabled=0 WHERE auth_provider='password'")
    warning.reset_mock()
    MigrationRunner(db).apply_all()
    assert not any("Creator password accounts" in call.args[0] for call in warning.call_args_list)


def test_copy_includes_latest_wal_commit_and_keeps_the_original_schema(tmp_path):
    import hashlib
    import json

    db = school(tmp_path)
    with closing(db.get_connection()) as source:
        source.execute("PRAGMA wal_autocheckpoint=0")
        source.execute("UPDATE School_audit_log SET details='before cutover'")
        source.commit()
        assert (tmp_path / "lamb_v4.db-wal").stat().st_size
        MigrationRunner(db).apply_all()
    state(db, upgraded=True)
    root = tmp_path / "pre-migration"
    backup, = root.iterdir()
    assert root.stat().st_mode & 0o777 == backup.stat().st_mode & 0o777 == 0o700
    info = json.loads((backup / "manifest.json").read_text())
    image = backup / "lamb_v4.db"
    assert image.stat().st_mode & 0o777 == 0o600
    assert info["scope"] == "sqlite-only" and info["state"] == "committed"
    assert info["sha256"] == hashlib.sha256(image.read_bytes()).hexdigest()
    assert info["pending"] == [46] and 46 not in info["applied_before"]
    assert "before cutover" not in repr(info)
    with closing(sqlite3.connect(image.as_uri() + "?mode=ro", uri=True)) as copy:
        assert copy.execute("SELECT details FROM School_audit_log WHERE id=77").fetchone() == ("before cutover",)
        assert not copy.execute("SELECT 1 FROM School_schema_version WHERE version=46").fetchall()
        assert "actor_lti_user_id" not in {r[1] for r in copy.execute("PRAGMA table_info(School_audit_log)")}
    MigrationRunner(db).apply_all()
    assert list(root.iterdir()) == [backup]


@pytest.mark.parametrize("failure", ["disk", "link", "manifest"])
def test_failed_backup_refuses_the_upgrade_before_any_changes(tmp_path, monkeypatch, failure):
    from lamb import upgrade_guard

    db = school(tmp_path)

    def fail(*args):
        raise OSError("Unwritable")

    if failure == "link":
        (tmp_path / "pre-migration").symlink_to(tmp_path, target_is_directory=True)
    else:
        monkeypatch.setattr(upgrade_guard, "atomic_json" if failure == "manifest" else "_copy_database", fail)
    with pytest.raises(RuntimeError, match="Cannot verify a private pre-migration copy"):
        MigrationRunner(db).apply_all()
    state(db, upgraded=False)


def test_database_copy_and_receipt_account_for_the_omitted_branch(tmp_path):
    import json

    db = school(tmp_path, pending=(47,))
    graph = {"history": {"currentId": "a", "messages": {
        "q": {"id": "q", "role": "user", "parentId": None, "content": "Question", "childrenIds": ["a", "b"]},
        "a": {"id": "a", "role": "assistant", "parentId": "q", "content": "Chosen", "childrenIds": []},
        "b": {"id": "b", "role": "assistant", "parentId": "q", "content": "Alternative", "childrenIds": []},
    }}}
    with closing(db.get_connection()) as conn, conn:
        conn.execute("CREATE TABLE School_conversations (id TEXT, chat TEXT)")
        conn.execute("INSERT INTO School_conversations VALUES ('synthetic_id',?)", (json.dumps(graph),))
        conn.execute("CREATE TABLE School_chat_imports (native_id TEXT)")
        conn.execute("INSERT INTO School_chat_imports VALUES ('synthetic_id')")
        conn.execute("CREATE TABLE School_attachment_blobs (digest TEXT, content BLOB)")
        conn.execute("INSERT INTO School_attachment_blobs VALUES ('one',x'01'),('two',x'02')")
        conn.execute("CREATE TABLE School_conversation_attachments "
                     "(id TEXT, message_id TEXT, conversation_id TEXT, digest TEXT)")
        conn.execute("INSERT INTO School_conversation_attachments VALUES "
                     "('f1','b','synthetic_id','one'),('f2','a','synthetic_id','two'),('f3','b','synthetic_id','two')")
    MigrationRunner(db).apply_all()
    folder, = (tmp_path / "pre-migration").iterdir()
    receipt = json.loads((folder / "manifest.json").read_text())
    assert receipt["state"] == "committed"
    assert receipt["conversation_adjustments"] == {"47": {
        "conversations": 1, "omitted_messages": 1, "omitted_files": 2, "duplicate_files": 0,
        "files_kept_with_chat": 0, "blobs_released": 1}}
    assert not any(token in repr(receipt) for token in ("Chosen", "Alternative", "synthetic_id"))
    with closing(db.get_connection()) as live, closing(sqlite3.connect(folder / "lamb_v4.db")) as original:
        read = "SELECT chat FROM School_conversations"
        assert json.loads(original.execute(read).fetchone()[0]) == graph
        assert set(json.loads(live.execute(read).fetchone()[0])["history"]["messages"]) == {"q", "a"}
        assert original.execute("SELECT COUNT(*) FROM School_conversation_attachments").fetchone() == (3,)
        assert live.execute("SELECT id FROM School_conversation_attachments").fetchall() == [("f2",)]
        assert live.execute("SELECT digest FROM School_attachment_blobs").fetchall() == [("two",)]


def test_no_connection_cannot_mark_a_database_ready():
    db = SimpleNamespace(table_prefix="School_", get_connection=lambda: None)
    with pytest.raises(RuntimeError, match="connection for migrations"):
        MigrationRunner(db).apply_all()


@pytest.mark.parametrize("old_table", [False, True])
def test_repairing_older_unnamed_versions_still_protects_the_previous_schema(tmp_path, old_table):
    import json

    db = school(tmp_path, pending=())
    with closing(db.get_connection()) as conn, conn:
        if old_table:
            conn.execute("ALTER TABLE School_schema_version DROP COLUMN name")
        else:
            conn.execute("UPDATE School_schema_version SET name=NULL WHERE version=26")
    MigrationRunner(db).apply_all()
    MigrationRunner(db).apply_all()
    folder, = (tmp_path / "pre-migration").iterdir()
    info = json.loads((folder / "manifest.json").read_text())
    assert info["pending"] == [] and info["identity_repairs"] == [26] and info["state"] == "committed"
    with closing(sqlite3.connect(folder / "lamb_v4.db")) as original:
        columns = {row[1] for row in original.execute("PRAGMA table_info(School_schema_version)")}
        assert ("name" not in columns) == old_table
        assert not original.execute("SELECT 1 FROM sqlite_master WHERE name='School_api_keys'").fetchall()
    with closing(db.get_connection()) as current:
        assert current.execute("SELECT name FROM School_schema_version WHERE version=26").fetchone()[0]
        assert current.execute("SELECT 1 FROM sqlite_master WHERE name='School_api_keys'").fetchone()
