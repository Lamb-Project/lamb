"""LambDatabaseManager.create_database_and_tables, tested directly (#611).

Pins the base schema the method creates and its error contract before the database
manager is split into a package of mixins. A pure move must keep all of it.

Error contract today: a database error is caught, logged at ERROR level with SQLite's
message and not raised; a failed connection is logged the same way; any other
exception reaches the caller. Because database errors are not raised, the happy-path
tests also check that nothing was logged at ERROR level.
"""
import logging
import os
import sqlite3
from contextlib import closing

import pytest

import config
from lamb.database_manager import LambDatabaseManager
from lamb.migrations import LATEST_VERSION, MigrationRunner

PREFIX = 'T_'

# Every table the method creates: its columns in order, the column sets that carry a
# unique index (constraints included) and its foreign keys as
# (column, referenced table, referenced column, on delete).
BASE_TABLES = {
    'organizations': {
        'columns': ['id', 'slug', 'name', 'is_system', 'status', 'config', 'created_at', 'updated_at'],
        'unique': {('slug',)},
        'foreign_keys': set(),
    },
    'organization_roles': {
        'columns': ['id', 'organization_id', 'user_id', 'role', 'created_at', 'updated_at'],
        'unique': {('organization_id', 'user_id')},
        'foreign_keys': {('organization_id', 'organizations', 'id', 'CASCADE'),
                         ('user_id', 'Creator_users', 'id', 'CASCADE')},
    },
    'usage_logs': {
        'columns': ['id', 'organization_id', 'user_id', 'assistant_id', 'usage_data', 'created_at'],
        'unique': set(),
        'foreign_keys': {('organization_id', 'organizations', 'id', 'NO ACTION'),
                         ('user_id', 'Creator_users', 'id', 'NO ACTION'),
                         ('assistant_id', 'assistants', 'id', 'NO ACTION')},
    },
    'model_permissions': {
        'columns': ['id', 'user_email', 'model_name', 'access_type'],
        'unique': {('user_email', 'model_name')},
        'foreign_keys': set(),
    },
    'assistants': {
        'columns': ['id', 'organization_id', 'name', 'description', 'owner', 'api_callback', 'system_prompt',
                    'prompt_template', 'RAG_endpoint', 'RAG_Top_k', 'RAG_collections', 'pre_retrieval_endpoint',
                    'post_retrieval_endpoint', 'created_at', 'updated_at'],
        'unique': {('organization_id', 'name', 'owner')},
        'foreign_keys': {('organization_id', 'organizations', 'id', 'NO ACTION')},
    },
    'lti_users': {
        'columns': ['id', 'assistant_id', 'assistant_name', 'group_id', 'group_name', 'assistant_owner',
                    'user_email', 'user_name', 'user_display_name', 'lti_context_id', 'lti_app_id'],
        'unique': {('user_email', 'assistant_id')},
        'foreign_keys': set(),
    },
    'assistant_publish': {
        'columns': ['assistant_id', 'assistant_name', 'assistant_owner', 'group_id', 'group_name',
                    'oauth_consumer_name', 'created_at'],
        'unique': {('oauth_consumer_name',)},
        'foreign_keys': {('assistant_id', 'assistants', 'id', 'CASCADE')},
    },
    'assistant_shares': {
        'columns': ['id', 'assistant_id', 'shared_with_user_id', 'shared_by_user_id', 'shared_at'],
        'unique': {('assistant_id', 'shared_with_user_id')},
        'foreign_keys': {('assistant_id', 'assistants', 'id', 'CASCADE'),
                         ('shared_with_user_id', 'Creator_users', 'id', 'CASCADE'),
                         ('shared_by_user_id', 'Creator_users', 'id', 'CASCADE')},
    },
    'assistant_usage_totals': {
        'columns': ['assistant_id', 'prompt_tokens_total', 'completion_tokens_total', 'total_tokens_total',
                    'cost_usd_total', 'updated_at'],
        'unique': set(),
        'foreign_keys': {('assistant_id', 'assistants', 'id', 'CASCADE')},
    },
    'assistant_quota_alerts': {
        'columns': ['id', 'assistant_id', 'quota_limit_usd', 'thresholds_config', 'current_alert_level',
                    'is_blocked', 'updated_at'],
        'unique': {('assistant_id',)},
        'foreign_keys': {('assistant_id', 'assistants', 'id', 'CASCADE')},
    },
    'Creator_users': {
        'columns': ['id', 'organization_id', 'user_email', 'user_name', 'user_type', 'user_config',
                    'created_at', 'updated_at'],
        'unique': {('user_email',)},
        'foreign_keys': {('organization_id', 'organizations', 'id', 'NO ACTION')},
    },
    'api_keys': {
        'columns': ['id', 'key_hash', 'key_prefix', 'creator_user_id', 'organization_id', 'label', 'status',
                    'created_at', 'last_used_at', 'expires_at'],
        'unique': {('key_hash',)},
        'foreign_keys': {('creator_user_id', 'Creator_users', 'id', 'CASCADE'),
                         ('organization_id', 'organizations', 'id', 'CASCADE')},
    },
    'collections': {
        'columns': ['id', 'organization_id', 'collection_name', 'owner', 'metadata', 'created_at', 'updated_at'],
        'unique': {('id',), ('organization_id', 'collection_name')},
        'foreign_keys': {('organization_id', 'organizations', 'id', 'NO ACTION')},
    },
    'config': {
        'columns': ['id', 'config'],
        'unique': set(),
        'foreign_keys': set(),
    },
}

# The explicitly named indexes, by name without the idx_<prefix> part:
# (table, columns, unique).
NAMED_INDEXES = {
    'organizations_slug': ('organizations', ('slug',), True),
    'organizations_status': ('organizations', ('status',), False),
    'organizations_is_system': ('organizations', ('is_system',), False),
    'org_roles_org': ('organization_roles', ('organization_id',), False),
    'org_roles_user': ('organization_roles', ('user_id',), False),
    'org_roles_role': ('organization_roles', ('role',), False),
    'usage_logs_org_date': ('usage_logs', ('organization_id', 'created_at'), False),
    'usage_logs_user_date': ('usage_logs', ('user_id', 'created_at'), False),
    'assistants_org': ('assistants', ('organization_id',), False),
    'assistant_shares_assistant': ('assistant_shares', ('assistant_id',), False),
    'assistant_shares_shared_with': ('assistant_shares', ('shared_with_user_id',), False),
    'creator_users_org': ('Creator_users', ('organization_id',), False),
    'creator_users_type': ('Creator_users', ('user_type',), False),
    'api_keys_hash': ('api_keys', ('key_hash',), True),
    'api_keys_user': ('api_keys', ('creator_user_id',), False),
    'collections_org': ('collections', ('organization_id',), False),
}

# Columns the numbered migrations append to base tables (4, 9, 18 and 20); the code
# reads them everywhere, get_user_profile included.
MIGRATED_COLUMNS = {
    'Creator_users': ['enabled', 'lti_user_id', 'auth_provider', 'password_hash', 'role'],
    'usage_logs': ['model_name', 'provider'],
}

DB_LOGGER = 'lamb.database_manager'


def is_db_logger(name):
    return name == DB_LOGGER or name.startswith(DB_LOGGER + '.')


@pytest.fixture
def db_errors(caplog):
    """Messages logged at ERROR level by the database manager (one logger or several after the split)."""
    for name in [DB_LOGGER, *logging.root.manager.loggerDict]:
        if is_db_logger(name):
            caplog.set_level(logging.WARNING, logger=name)
    return lambda: [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR and is_db_logger(r.name)]


@pytest.fixture
def bare(tmp_path):
    """A manager whose constructor has not run: no migrations, no system organization."""
    manager = LambDatabaseManager.__new__(LambDatabaseManager)
    manager.table_prefix = PREFIX
    manager.db_path = str(tmp_path / 'lamb_v4.db')
    return manager


@pytest.fixture
def new_manager(tmp_path, monkeypatch):
    """The real constructor on an empty directory, with no Open WebUI call."""
    monkeypatch.setattr(config, 'LAMB_DB_PATH', str(tmp_path / 'lamb'))
    monkeypatch.setattr(LambDatabaseManager, '_system_org_initialized', False)
    monkeypatch.setattr(LambDatabaseManager, '_ready_databases', set())
    monkeypatch.setattr(LambDatabaseManager, 'ensure_system_admin', lambda self, system_org_id, recover=False: None)
    return LambDatabaseManager


def track_connections(manager, monkeypatch, connect=None):
    """Record every connection the manager opens, to check afterwards that it was closed."""
    opened = []
    real = type(manager).get_connection

    def get_connection():
        connection = connect() if connect else real(manager)
        opened.append(connection)
        return connection

    monkeypatch.setattr(manager, 'get_connection', get_connection)
    return opened


def assert_closed(connections):
    assert connections, 'the method opened no connection'
    for connection in connections:
        with pytest.raises(sqlite3.ProgrammingError):  # "Cannot operate on a closed database."
            sqlite3.Connection.execute(connection, 'SELECT 1')


def user_tables(conn):
    return sorted(name for (name,) in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"))


def columns(conn, table):
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]


def describe(conn, prefix, table):
    name = prefix + table
    unique = {tuple(column[2] for column in conn.execute(f'PRAGMA index_info("{index[1]}")'))
              for index in conn.execute(f'PRAGMA index_list("{name}")').fetchall() if index[2]}
    foreign_keys = {(fk[3], fk[2].removeprefix(prefix), fk[4], fk[6])
                    for fk in conn.execute(f'PRAGMA foreign_key_list("{name}")')}
    return {'columns': columns(conn, name), 'unique': unique, 'foreign_keys': foreign_keys}


def named_indexes(conn, prefix):
    result = {}
    for name, table in conn.execute("SELECT name, tbl_name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL").fetchall():
        unique = next(index[2] for index in conn.execute(f'PRAGMA index_list("{table}")') if index[1] == name)
        indexed = tuple(column[2] for column in conn.execute(f'PRAGMA index_info("{name}")'))
        result[name] = (table.removeprefix(prefix), indexed, bool(unique))
    return result


def snapshot(path):
    """Every schema object and every row, comparable before and after a call."""
    with closing(sqlite3.connect(path)) as conn:
        schema = sorted(conn.execute('SELECT type, name, tbl_name, sql FROM sqlite_master'), key=repr)
        names = [name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        rows = {name: sorted(conn.execute(f'SELECT * FROM "{name}"'), key=repr) for name in names}
    return schema, rows


def test_fresh_database_gets_every_base_table_with_its_columns_and_indexes(bare, db_errors):
    assert bare.create_database_and_tables() is None
    assert db_errors() == []
    with closing(sqlite3.connect(bare.db_path)) as conn:
        # Every table carries the prefix; there is no other table.
        assert user_tables(conn) == sorted(PREFIX + table for table in BASE_TABLES)
        for table, expected in BASE_TABLES.items():
            assert describe(conn, PREFIX, table) == expected, table
        assert named_indexes(conn, PREFIX) == {
            f'idx_{PREFIX}{suffix}': spec for suffix, spec in NAMED_INDEXES.items()}
        # The singleton configuration row is seeded and nothing else is.
        assert conn.execute(f'SELECT id, config FROM {PREFIX}config').fetchall() == [(1, '{}')]
        for table in BASE_TABLES:
            if table != 'config':
                assert conn.execute(f'SELECT COUNT(*) FROM "{PREFIX}{table}"').fetchone() == (0,), table


def test_running_it_again_changes_nothing_and_keeps_existing_rows(bare, db_errors):
    bare.create_database_and_tables()
    with closing(sqlite3.connect(bare.db_path)) as conn, conn:
        conn.execute(f"UPDATE {PREFIX}config SET config = ? WHERE id = 1", ('{"kept": true}',))
        conn.execute(f"INSERT INTO {PREFIX}organizations (slug, name, config, created_at, updated_at) "
                     "VALUES ('kept', 'Kept', '{}', 1, 1)")
    before = snapshot(bare.db_path)
    assert bare.create_database_and_tables() is None
    assert snapshot(bare.db_path) == before
    assert db_errors() == []


def test_a_new_manager_creates_the_database_and_migrates_it_to_the_latest_version(new_manager, tmp_path, db_errors):
    db = new_manager()
    assert db.db_path == str(tmp_path / 'lamb' / 'lamb_v4.db') and os.path.exists(db.db_path)
    assert db.get_organization_by_slug('lamb'), 'the constructor ran to the end'
    prefix = db.table_prefix
    runner = MigrationRunner(db)
    with closing(sqlite3.connect(db.db_path)) as conn:
        recorded = dict(conn.execute(f'SELECT version, name FROM {prefix}schema_version'))
        assert max(recorded) == LATEST_VERSION
        assert sorted(recorded) == runner._defined_versions(), 'every defined migration is applied'
        assert recorded == {version: runner._migration_identity(version) for version in recorded}
        # Base tables keep their columns; migrations only append.
        for table, expected in BASE_TABLES.items():
            assert columns(conn, prefix + table) == expected['columns'] + MIGRATED_COLUMNS.get(table, []), table
        # Tables the user profile reads that only migrations create.
        assert {prefix + t for t in ('rubrics', 'prompt_templates', 'kb_registry')} <= set(user_tables(conn))
    # Running it again on the migrated database is harmless, and so are the migrations.
    before = snapshot(db.db_path)
    assert db.create_database_and_tables() is None
    runner.apply_all()
    assert snapshot(db.db_path) == before
    assert db_errors() == []


def test_a_database_error_is_logged_with_its_cause_and_not_raised(bare, db_errors, monkeypatch):
    # An index already holds the name of the first base table, so CREATE TABLE IF NOT EXISTS fails.
    with closing(sqlite3.connect(bare.db_path)) as conn:
        conn.execute('CREATE TABLE unrelated (value TEXT)')
        conn.execute(f'CREATE INDEX {PREFIX}organizations ON unrelated(value)')
    opened = track_connections(bare, monkeypatch)
    assert bare.create_database_and_tables() is None
    assert any(f'there is already an index named {PREFIX}organizations' in message for message in db_errors())
    assert_closed(opened)


def test_an_unreachable_database_is_logged_and_nothing_is_created(bare, tmp_path, db_errors):
    bare.db_path = str(tmp_path / 'missing' / 'lamb_v4.db')
    assert bare.create_database_and_tables() is None
    assert any('unable to open database file' in message for message in db_errors())
    assert not (tmp_path / 'missing').exists()


class FailingCursor(sqlite3.Cursor):
    def execute(self, *args, **kwargs):
        raise RuntimeError('not a database error')


class FailingConnection(sqlite3.Connection):
    """A real connection whose statements fail with an exception that is not sqlite3.Error."""

    def cursor(self, factory=None):
        return super().cursor(FailingCursor)

    def execute(self, *args, **kwargs):
        raise RuntimeError('not a database error')


def test_errors_that_are_not_database_errors_reach_the_caller(bare, monkeypatch):
    opened = track_connections(bare, monkeypatch,
                               connect=lambda: sqlite3.connect(bare.db_path, factory=FailingConnection))
    with pytest.raises(RuntimeError, match='not a database error'):
        bare.create_database_and_tables()
    assert_closed(opened)
