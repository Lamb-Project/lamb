"""Upgrade real SQLite files through the same entry point as the service."""

import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from lamb.library.database.models import Base
from lamb.library.database.schema import migration_config

BACKEND = Path(__file__).resolve().parents[2]
BASELINE = "6e9a1d73b015"
SCRIPTS = ScriptDirectory.from_config(migration_config())
HEAD = SCRIPTS.get_current_head()


def start(directory, *, expect_success=True, code="init_db()"):
    run = subprocess.run(
        [sys.executable, "-c", "from lamb.library.database.connection import init_db\n" + code],
        cwd=directory,
        env={**os.environ, "LAMB_LIBRARY_PATH": str(directory), "PYTHONPATH": str(BACKEND)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert (run.returncode == 0) == expect_success, run.stderr
    return run


def legacy(directory):
    path = directory / "library-manager.db"
    engine = sa.create_engine(sa.URL.create("sqlite", database=str(path)))
    SCRIPTS.get_revision(BASELINE).module.baseline_metadata().create_all(engine)
    engine.dispose()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO organizations VALUES ('org', 'Escola', CURRENT_TIMESTAMP)")
        db.execute("INSERT INTO libraries VALUES ('lib','org','Lectures',NULL,CURRENT_TIMESTAMP)")
        db.execute("""
            INSERT INTO content_items (
                id, library_id, organization_id, title, source_type, base_path,
                page_count, image_count, permalink_base, import_plugin, status,
                created_at, updated_at
            ) VALUES ('item','lib','org','Lliçó 3','file','org/lib/item',3,1,
                      '/docs/org/lib/item','simple_import','ready',
                      CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
        """)
        db.execute("""
            INSERT INTO content_images VALUES ('image','item','1.png','Tree',1,CURRENT_TIMESTAMP)
        """)
        db.execute("""
            INSERT INTO import_jobs (
                id, content_item_id, library_id, organization_id, source_type, plugin_name,
                title, status, attempts, created_at, updated_at
            ) VALUES ('job','item','lib','org','file','simple_import','Notes','pending',
                      1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
        """)
    return path


def rows(db):
    return {
        name: db.execute(f'SELECT * FROM "{name}"').fetchall()
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        if name != "alembic_version"
    }


def test_empty_database_matches_models_and_restarts(tmp_path):
    directory = tmp_path / "reading 80%?"
    directory.mkdir()
    start(directory, code="init_db()\ninit_db()")
    start(directory)
    engine = sa.create_engine(
        sa.URL.create("sqlite", database=str(directory / "library-manager.db"))
    )
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").all() == [(HEAD,)]
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    engine.dispose()


@pytest.mark.parametrize("kind", ["current", "early", "empty_version", "folders"])
def test_adopt_unversioned_without_rebuilding_content(tmp_path, kind):
    path = legacy(tmp_path)
    with closing(sqlite3.connect(path)) as db, db:
        if kind == "early":
            db.execute("DROP INDEX idx_import_jobs_status_created")
        if kind == "empty_version":
            db.execute("CREATE TABLE alembic_version(version_num VARCHAR(32) PRIMARY KEY NOT NULL)")
        if kind == "folders":
            db.execute("CREATE TABLE content_folders(id TEXT PRIMARY KEY, title TEXT)")
            db.execute("INSERT INTO content_folders VALUES('folder', 'Seminaris')")
            db.execute(
                "ALTER TABLE content_items ADD COLUMN folder_id TEXT REFERENCES content_folders(id)"
            )
            db.execute("UPDATE content_items SET folder_id='folder'")
        db.execute("CREATE INDEX custom_titles ON content_items(title)")
        before = rows(db)
    start(tmp_path)
    start(tmp_path)
    with closing(sqlite3.connect(path)) as db:
        # The only addition to an imported document is its still unknown digest.
        assert not db.execute("SELECT 1 FROM content_items WHERE content_sha256 IS NOT NULL").fetchall()
        after = rows(db)
        after["content_items"] = [row[:-1] for row in after["content_items"]]
        assert {k: after[k] for k in before} == before
        assert db.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
        indexes = {
            name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
        assert {"custom_titles", "idx_import_jobs_status_created"} <= indexes
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("DELETE FROM libraries WHERE id='lib'")
        assert not db.execute("SELECT 1 FROM content_items").fetchall()
        assert not db.execute("SELECT 1 FROM content_images").fetchall()
        db.rollback()


@pytest.mark.parametrize(
    "defect",
    ["partial", "wrong", "index", "foreign", "other_revision", "stamped_partial", "required_extra"],
)
def test_refuse_unknown_layouts_without_stamping_or_repairing(tmp_path, defect):
    path = legacy(tmp_path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP INDEX idx_import_jobs_status_created")
        if defect == "partial":
            db.execute("DROP TABLE import_jobs")
        if defect == "wrong":
            db.execute("ALTER TABLE content_items RENAME COLUMN title TO broken")
        if defect == "index":
            db.execute("CREATE INDEX idx_import_jobs_status_created ON import_jobs(title)")
        if defect == "foreign":
            db.execute("UPDATE content_images SET content_item_id='other'")
        if defect == "stamped_partial":
            db.execute("DROP TABLE content_images")
            db.execute("CREATE TABLE alembic_version(version_num VARCHAR(32) PRIMARY KEY NOT NULL)")
            db.execute("INSERT INTO alembic_version VALUES (?)", (BASELINE,))
        if defect == "required_extra":
            db.execute("DELETE FROM import_jobs")
            db.execute("ALTER TABLE import_jobs ADD COLUMN required_extra TEXT NOT NULL")
        if defect == "other_revision":
            db.execute("CREATE TABLE alembic_version(version_num VARCHAR(32) PRIMARY KEY NOT NULL)")
            db.execute("INSERT INTO alembic_version VALUES ('77979a6f7fd8')")
        before = list(db.iterdump())
    failed = start(tmp_path, expect_success=False)
    assert "Library Manager" in failed.stderr
    with closing(sqlite3.connect(path)) as db:
        assert list(db.iterdump()) == before


def alembic(tmp_path, *arguments):
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(BACKEND / "lamb/library/alembic.ini"), *arguments],
        cwd=tmp_path,
        env={**os.environ, "LAMB_LIBRARY_PATH": str(tmp_path), "PYTHONPATH": str(BACKEND)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_autogenerated_batch_preserves_parent_and_child_records(tmp_path, monkeypatch):
    """Exercise a real parent-table rebuild on a disposable revision history."""
    path = legacy(tmp_path)
    start(tmp_path)
    with closing(sqlite3.connect(path)) as db:
        before = rows(db)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    package = scratch / "lamb/library"
    package.mkdir(parents=True)
    for name in ("lamb/data_path.py", "lamb/library/settings.py", "lamb/library/alembic.ini"):
        shutil.copyfile(BACKEND / name, scratch / name)
    shutil.copytree(BACKEND / "lamb/library/database", package / "database",
                    ignore=shutil.ignore_patterns("__pycache__"))
    models = package / "database/models.py"
    source = models.read_text()
    assert source.count("import_config = Column(Text,") == 1
    models.write_text(
        source.replace("import_config = Column(Text,", "import_config = Column(String(500),")
    )
    monkeypatch.setattr(sys.modules[__name__], "BACKEND", scratch)
    run = alembic(tmp_path, "revision", "--autogenerate", "-m", "temporary batch test")
    assert run.returncode == 0, run.stderr
    scripts = list(scratch.glob("lamb/library/database/migrations/versions/*temporary_batch_test*.py"))
    assert len(scripts) == 1 and "batch_alter_table" in scripts[0].read_text()
    start(tmp_path)
    with closing(sqlite3.connect(path)) as db:
        assert rows(db) == before
        types = {row[1]: row[2] for row in db.execute("PRAGMA table_info(libraries)")}
        assert types["import_config"] == "VARCHAR(500)"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_cli_check_and_empty_round_trip(tmp_path):
    start(tmp_path)
    for args in [("check",), ("downgrade", "base"), ("upgrade", "head"), ("check",)]:
        run = alembic(tmp_path, *args)
        assert run.returncode == 0, run.stderr
    start(tmp_path)


def test_downgrade_refuses_real_records(tmp_path):
    path = legacy(tmp_path)
    start(tmp_path)
    with closing(sqlite3.connect(path)) as db:
        before = list(db.iterdump())
    run = alembic(tmp_path, "downgrade", "base")
    assert run.returncode != 0 and "populated Library Manager" in run.stderr
    with closing(sqlite3.connect(path)) as db:
        assert list(db.iterdump()) == before


def test_failed_revision_releases_lock_and_rolls_back_ddl_and_stamp(tmp_path):
    path = legacy(tmp_path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP INDEX idx_import_jobs_status_created")
        before = list(db.iterdump())
    start(
        tmp_path,
        code="""
from unittest.mock import patch
from lamb.library.database import connection

def stop(cfg, dest):
    conn = cfg.attributes['connection']
    conn.exec_driver_sql("CREATE TABLE should_roll_back(id TEXT)")
    raise ValueError('injected failure')

with patch('lamb.library.database.schema.command.upgrade', stop):
    try:
        init_db()
    except ValueError as exc:
        assert 'injected failure' in str(exc)
    else:
        raise AssertionError('upgrade should have failed')
assert connection._SessionLocal is None and connection._engine is None
with connection.lock_directory():
    pass
""",
    )
    with closing(sqlite3.connect(path)) as db:
        assert list(db.iterdump()) == before
    start(tmp_path)


def test_one_import_queue_and_foreign_key_enforcement(tmp_path):
    start(
        tmp_path,
        code="""
from lamb.library.database import connection
from sqlalchemy import text
init_db()
queue = connection.lock_directory()
with connection.get_session_direct() as session:
    assert session.scalar(text('PRAGMA foreign_keys')) == 1
    assert session.scalar(text('PRAGMA journal_mode')) == 'wal'
try:
    connection.lock_directory()
except RuntimeError as exc:
    assert 'Another process' in str(exc)
else:
    raise AssertionError('only one process may run the imports')
""",
    )
