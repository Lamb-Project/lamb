import json
import sqlite3

import pytest

import sys
from pathlib import Path

# By file and not through a package called scripts: an installed package of that name would shadow it.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from migrate_chat_retention import migrate  # noqa: E402


@pytest.fixture
def database(tmp_path):
    path = tmp_path / 'webui.db'
    with sqlite3.connect(path) as db:
        db.executescript('''
            CREATE TABLE "group" (id TEXT PRIMARY KEY, permissions TEXT, user_ids TEXT);
            CREATE TABLE config (id INTEGER PRIMARY KEY, data TEXT, version INTEGER,
                                 created_at TEXT, updated_at TEXT);
            CREATE TABLE chat (id TEXT PRIMARY KEY, chat TEXT, archived INTEGER);
        ''')
        db.execute('INSERT INTO "group" VALUES (?, ?, ?)',
                   ('legacy', json.dumps({'chat': {'delete': True, 'edit': True},
                                          'workspace': {'models': False}}), '["student"]'))
        db.execute('INSERT INTO config VALUES (1, ?, 0, "original", NULL)',
                   (json.dumps({'user': {'permissions': {'chat': {'delete': True,
                                                                 'file_upload': False}}},
                                'other': {'preserve': 'yes'}}),))
        db.execute('INSERT INTO chat VALUES ("transcript", "unchanged", 1)')
    return path


def rows(path):
    with sqlite3.connect(path) as db:
        return {name: db.execute(f'SELECT * FROM "{name}"').fetchall()
                for name in ['group', 'config', 'chat']}


def test_dry_run_changes_nothing(database):
    before = database.read_bytes()
    result = migrate(database)
    assert result['groups_changed'] == result['configs_changed'] == 1
    assert not result['backup_created']
    assert database.read_bytes() == before


def test_apply_preserves_data_and_backups_wal(database, tmp_path):
    with sqlite3.connect(database) as writer:
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('INSERT INTO chat VALUES ("in-wal", "also retained", 0)')
        writer.commit()
        before = rows(database)
        backup = tmp_path / 'before.sqlite'
        result = migrate(database, apply=True, backup=backup)
        assert result['backup_created']
        assert rows(backup) == before
    assert backup.stat().st_mode & 0o777 == 0o600
    after = rows(database)
    assert after['chat'] == before['chat']
    assert after['group'][0][2] == before['group'][0][2]
    assert after['config'][0][2:] == before['config'][0][2:]
    permissions = json.loads(after['group'][0][1])
    assert permissions == {'chat': {'delete': False, 'edit': True},
                           'workspace': {'models': False}}
    config = json.loads(after['config'][0][1])
    assert config['user']['permissions']['chat'] == {'delete': False, 'file_upload': False}
    assert config['other'] == {'preserve': 'yes'}
    second_backup = tmp_path / 'unneeded.sqlite'
    result = migrate(database, apply=True, backup=second_backup)
    assert result['groups_changed'] == result['configs_changed'] == 0
    assert not second_backup.exists()
    assert rows(database) == after


@pytest.mark.parametrize('bad', ['{broken', '[]', '{"chat": null}', '{"chat": true}'])
def test_bad_permissions_fail_without_partial_changes(database, tmp_path, bad):
    with sqlite3.connect(database) as db:
        db.execute('INSERT INTO "group" VALUES ("broken", ?, "[]")', (bad,))
    before = rows(database)
    backup = tmp_path / 'refused.sqlite'
    with pytest.raises(ValueError):
        migrate(database, apply=True, backup=backup)
    assert rows(database) == before
    assert not backup.exists()


def test_empty_config_and_null_group(database, tmp_path):
    with sqlite3.connect(database) as db:
        db.execute('DELETE FROM config')
        db.execute('UPDATE "group" SET permissions=NULL')
    migrate(database, apply=True, backup=tmp_path / 'empty.sqlite')
    after = rows(database)
    assert json.loads(after['config'][0][1])['user']['permissions']['chat']['delete'] is False
    assert json.loads(after['group'][0][1]) == {'chat': {'delete': False}}


@pytest.mark.parametrize('symlink', [False, True])
def test_backup_never_overwrites(database, tmp_path, symlink):
    backup = tmp_path / 'exists.sqlite'
    if symlink:
        backup.symlink_to(database)
    else:
        backup.write_text('leave me alone')
    before = rows(database)
    with pytest.raises(FileExistsError):
        migrate(database, apply=True, backup=backup)
    assert rows(database) == before
    if not symlink:
        assert backup.read_text() == 'leave me alone'


def test_apply_requires_backup(database):
    with pytest.raises(ValueError, match='requires --backup'):
        migrate(database, apply=True)


def test_missing_database_is_not_created(tmp_path):
    missing = tmp_path / 'missing.db'
    with pytest.raises(FileNotFoundError):
        migrate(missing)
    assert not missing.exists()
