"""Exercise LAMB's publication-group SQL against an isolated OWI-shaped database."""
import json
import sqlite3

import pytest
from lamb.owi_bridge.owi_group import OwiGroupManager


@pytest.fixture
def manager(tmp_path):
    database = tmp_path / 'webui.db'
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE "group" (id TEXT, user_id TEXT, name TEXT, '
                   'description TEXT, data TEXT, meta TEXT, permissions TEXT, '
                   'user_ids TEXT, created_at INTEGER, updated_at INTEGER)')

    class Adapter:
        def get_connection(self):
            return sqlite3.connect(database)

        def execute_query(self, query, params=(), fetch_one=False):
            with self.get_connection() as db:
                result = db.execute(query, params)
                return result.fetchone() if fetch_one else result.fetchall()

    result = OwiGroupManager.__new__(OwiGroupManager)
    result.db = Adapter()
    return result


@pytest.mark.parametrize('permissions', [None, {}, {'chat': {'delete': True, 'edit': True}}])
def test_new_group_cannot_grant_deletion(manager, permissions):
    before = json.dumps(permissions)
    group = manager.create_group('assistant_7', 'teacher', permissions=permissions,
                                 user_ids=['student'])
    assert group['permissions']['chat']['delete'] is False
    assert group['user_ids'] == ['student']
    assert json.dumps(permissions) == before


def test_default_and_explicit_update_preserve_other_rights(manager):
    group = manager.create_group('activity_7', 'teacher')
    assert group['permissions']['chat']['delete'] is False
    updated = manager.update_group(group['id'], permissions={
        'chat': {'delete': True, 'file_upload': False}, 'features': {'web_search': True}})
    assert updated['permissions'] == {
        'chat': {'delete': False, 'file_upload': False}, 'features': {'web_search': True}}


def test_reuse_reconciles_legacy_group_without_losing_members(manager):
    group = manager.create_group('assistant_7', 'teacher', user_ids=['student', 'teacher'])
    with manager.db.get_connection() as db:
        db.execute('UPDATE "group" SET permissions=? WHERE id=?',
                   ('{"chat":{"delete":true,"edit":true}}', group['id']))
    reused = manager.create_group('assistant_7', 'teacher')
    assert reused['id'] == group['id']
    assert reused['user_ids'] == ['student', 'teacher']
    assert reused['permissions']['chat'] == {'delete': False, 'edit': True}
