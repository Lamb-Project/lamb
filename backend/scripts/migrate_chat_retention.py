#!/usr/bin/env python3
"""Backfill OWI SQLite chat-retention permissions. Dry-run unless --apply.

Stop LAMB and OWI writers before applying; restart OWI afterward to reload config.
Only group.permissions and config.data are changed. No application imports.
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3


def object_value(raw, label, allow_null=False):
    value = json.loads(raw) if raw is not None else None
    if value is None and allow_null:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def deny_delete(value, path):
    for key in path:
        child = value.setdefault(key, {})
        if not isinstance(child, dict):
            raise ValueError(f"{'.'.join(path)} must contain JSON objects")
        value = child
    value['delete'] = False


def plan(conn):
    changes = []
    groups = conn.execute('SELECT id, permissions FROM "group"').fetchall()
    configs = conn.execute('SELECT id, data FROM config').fetchall()
    for ident, raw in groups:
        value = object_value(raw, 'group permissions', allow_null=True)
        before = json.dumps(value, sort_keys=True)
        deny_delete(value, ['chat'])
        if before != json.dumps(value, sort_keys=True):
            changes.append(('group', ident, json.dumps(value)))
    for ident, raw in configs:
        value = object_value(raw, 'config data')
        before = json.dumps(value, sort_keys=True)
        deny_delete(value, ['user', 'permissions', 'chat'])
        if before != json.dumps(value, sort_keys=True):
            changes.append(('config', ident, json.dumps(value)))
    if not configs:
        changes.append(('new_config', 1, json.dumps({
            'user': {'permissions': {'chat': {'delete': False}}}
        })))
    return changes, len(groups)


def backup_database(db_path, backup_path):
    # O_EXCL refuses existing files, including symlinks. SQLite backup includes WAL.
    fd = os.open(backup_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True)) as source:
        with closing(sqlite3.connect(str(backup_path))) as destination:
            source.backup(destination)
            if destination.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Backup integrity check failed; database unchanged')


def migrate(db_path, apply=False, backup=None):
    db_path = Path(db_path).resolve(strict=True)
    if apply and backup is None:
        raise ValueError('--apply requires --backup with a new destination')
    mode = 'rw' if apply else 'ro'
    conn = sqlite3.connect(db_path.as_uri() + '?mode=' + mode, uri=True, timeout=10)
    try:
        # A writer lock keeps the validated state and the backup consistent.
        conn.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
        changes, group_count = plan(conn)
        report = {'mode': 'apply' if apply else 'dry-run', 'groups_scanned': group_count,
                  'groups_changed': sum(row[0] == 'group' for row in changes),
                  'configs_changed': sum(row[0] != 'group' for row in changes),
                  'backup_created': False}
        if apply and changes:
            backup_database(db_path, Path(backup).absolute())
            report['backup_created'] = True
            for table, ident, data in changes:
                if table == 'group':
                    conn.execute('UPDATE "group" SET permissions=? WHERE id=?', (data, ident))
                elif table == 'config':
                    conn.execute('UPDATE config SET data=? WHERE id=?', (data, ident))
                else:
                    conn.execute('INSERT INTO config (id, data, version, created_at) '
                                 'VALUES (?, ?, 0, CURRENT_TIMESTAMP)', (ident, data))
            conn.commit()
        else:
            conn.rollback()
        return report
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db-path', required=True, type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--backup', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(migrate(args.db_path, args.apply, args.backup), sort_keys=True))
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f'Retention migration refused: {exc}\n')


if __name__ == '__main__':
    main()
