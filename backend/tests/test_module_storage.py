"""An installed activity's endpoints must never start on a partial schema."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from types import SimpleNamespace

import pytest

from lamb.modules.storage import install_module_schema


@pytest.fixture
def database(tmp_path):
    return SimpleNamespace(get_connection=lambda: sqlite3.connect(tmp_path / "module.db", timeout=5))


def module(*statements):
    return SimpleNamespace(name="sample", get_migrations=lambda: list(statements))


TABLE = "CREATE TABLE IF NOT EXISTS sample_items (id INTEGER PRIMARY KEY, title TEXT NOT NULL)"
INDEX = "CREATE INDEX IF NOT EXISTS idx_title ON sample_items(title)"


def test_empty_migrations_do_not_open_a_connection():
    install_module_schema(None, module("", " "))


def test_startup_error_if_database_unavailable():
    with pytest.raises(RuntimeError, match="sample"):
        install_module_schema(SimpleNamespace(get_connection=lambda: None), module(TABLE))


def test_no_partial_tables_after_a_failed_index(database):
    with pytest.raises(sqlite3.OperationalError, match="column"):
        install_module_schema(database, module(TABLE, "CREATE INDEX bad ON sample_items(missing)"))
    with closing(database.get_connection()) as db:
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == []
    install_module_schema(database, module(TABLE, INDEX))


def test_existing_data_survives_a_failed_upgrade(database):
    install_module_schema(database, module(TABLE))
    with closing(database.get_connection()) as db, db:
        db.execute("INSERT INTO sample_items VALUES(1, 'Original')")
    with pytest.raises(sqlite3.OperationalError, match="column"):
        install_module_schema(database, module(TABLE, INDEX, "CREATE INDEX bad ON sample_items(missing)"))
    with closing(database.get_connection()) as db:
        assert db.execute("SELECT title FROM sample_items").fetchall() == [("Original",)]
        assert db.execute("PRAGMA index_list(sample_items)").fetchall() == []


def test_multiple_workers_install_and_recheck_the_same_schema(database):
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: install_module_schema(database, module(TABLE, INDEX)), range(12)))
    with closing(database.get_connection()) as db:
        assert db.execute("SELECT name FROM sqlite_master ORDER BY name").fetchall() == [
            ("idx_title",), ("sample_items",)
        ]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
