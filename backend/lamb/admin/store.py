"""Durable administrative proposals. Approval and configuration writes are atomic.

No credentials are stored in proposals or public responses. The full configuration
is read only inside the service; its hash detects concurrent changes, including
changes made through older administration endpoints.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from urllib.parse import urlencode

from .catalog import FORMS, SECTIONS, project, propose_config, section_for

PROPOSAL_TTL = 600
REVIEW_TTL = 300


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def migrate(cursor, prefix):
    if not re.fullmatch(r'[A-Za-z0-9_]*', prefix):
        raise ValueError('Invalid database table prefix')
    cursor.execute(f'''CREATE TABLE IF NOT EXISTS {prefix}admin_changes (
        id TEXT PRIMARY KEY, actor_id INTEGER NOT NULL, organization_id INTEGER NOT NULL,
        mode TEXT NOT NULL, section TEXT NOT NULL, source_session TEXT NOT NULL,
        proposal TEXT NOT NULL, proposal_digest TEXT NOT NULL, state_hash TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL, completed_at INTEGER,
        review_nonce_hash TEXT, review_expires_at INTEGER,
        FOREIGN KEY(actor_id) REFERENCES {prefix}Creator_users(id) ON DELETE CASCADE,
        FOREIGN KEY(organization_id) REFERENCES {prefix}organizations(id) ON DELETE CASCADE)''')
    cursor.execute(f'''CREATE INDEX IF NOT EXISTS {prefix}admin_changes_actor
        ON {prefix}admin_changes(actor_id, created_at)''')


class Store:
    def __init__(self, db=None, clock=time.time):
        if db is None:
            from lamb.database_manager import LambDatabaseManager
            db = LambDatabaseManager()
        self.db = db
        self.prefix = db.table_prefix
        self.clock = clock

    @contextmanager
    def connection(self, write=False):
        connection = self.db.get_connection()
        if connection is None:
            raise RuntimeError('Administrative storage is unavailable')
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                if write:
                    connection.execute('BEGIN IMMEDIATE')
                yield connection
        finally:
            connection.close()

    def _actor(self, connection, actor_id):
        row = connection.execute(f'''SELECT u.id, u.organization_id, u.enabled,
            u.role, u.user_type, o.is_system, r.role AS org_role
            FROM {self.prefix}Creator_users u
            JOIN {self.prefix}organizations o ON o.id=u.organization_id
            LEFT JOIN {self.prefix}organization_roles r
                ON r.user_id=u.id AND r.organization_id=u.organization_id
            WHERE u.id=?''', (actor_id,)).fetchone()
        if row is None or not row['enabled'] or row['user_type'] != 'creator':
            raise PermissionError('An enabled administrator account is required')
        actor = dict(row)
        actor['system'] = actor['role'] == 'admin' and bool(actor['is_system'])
        if not actor['system'] and actor['org_role'] not in {'owner', 'admin'}:
            raise PermissionError('Administrative access is no longer available')
        return actor

    @staticmethod
    def _mode(actor, mode):
        if mode not in {'admin', 'org-admin'}:
            raise ValueError('Choose admin or org-admin mode')
        if mode == 'admin' and not actor['system']:
            raise PermissionError('Installation administrator mode is unavailable to this account')
        return mode == 'admin'

    def _organization(self, connection, actor, mode, slug):
        self._mode(actor, mode)
        if not slug:
            if mode == 'admin':
                raise ValueError('Name the target organization explicitly with --org')
            query, arguments = 'id=?', (actor['organization_id'],)
        else:
            query, arguments = 'slug=?', (slug,)
        row = connection.execute(f'SELECT * FROM {self.prefix}organizations WHERE {query}', arguments).fetchone()
        if row is None or (not actor['system'] and row['id'] != actor['organization_id']):
            raise PermissionError('Organization is unavailable in this administrative scope')
        organization = dict(row)
        organization['config'] = json.loads(row['config'] or '{}')
        if not isinstance(organization['config'], dict):
            raise ValueError('Stored organization configuration needs correction in the human form')
        return organization

    @staticmethod
    def _identity(organization):
        return {key: organization[key] for key in ('id', 'slug', 'name', 'status', 'is_system')}

    @staticmethod
    def _state_hash(organization):
        return digest(encoded({key: organization[key] for key in ('id', 'slug', 'name', 'status', 'is_system', 'config')}))

    def menu(self, actor_id, mode='org-admin', org=None):
        with self.connection() as connection:
            actor = self._actor(connection, actor_id)
            installation = self._mode(actor, mode)
            target = self._organization(connection, actor, mode, org) if org or not installation else None
            rows = connection.execute(
                f'SELECT id, slug, name, status, is_system FROM {self.prefix}organizations '
                + ('' if actor['system'] else 'WHERE id=? ') + 'ORDER BY is_system DESC, name',
                () if actor['system'] else (actor['organization_id'],)).fetchall()
            return {
                'mode': mode, 'organization': self._identity(target) if target else None,
                'organizations': [dict(row) for row in rows],
                'settings': [{'id': name, 'label': section.label, 'bundle': section.bundle,
                              'handling': 'proposal', 'requires_organization': True,
                              'fields': [item.public(key) for key, item in section.fields.items()],
                              'impact': section.impact}
                             for name, section in SECTIONS.items()
                             if installation or not section.system_only],
                'human_forms': [{'id': name, 'label': data[0], 'bundle': data[1],
                                 'handling': 'human-form', 'requires_organization': not data[4]}
                                for name, data in FORMS.items() if installation or not data[4]],
                'approval': 'Every changed option is reviewed by the human before execution. No agent approve command exists.',
                'credentials': 'Use the human form. Do not send credentials, tokens, codes or passwords to LEGATUS.',
            }

    def read(self, actor_id, section_name, mode='org-admin', org=None):
        with self.connection() as connection:
            actor = self._actor(connection, actor_id)
            section = section_for(section_name, self._mode(actor, mode))
            target = self._organization(connection, actor, mode, org)
            return {'organization': self._identity(target), 'section': section_name,
                    'values': project(section, target['config']), 'impact': section.impact}

    def form(self, actor_id, name, mode='org-admin', org=None):
        with self.connection() as connection:
            actor = self._actor(connection, actor_id)
            installation = self._mode(actor, mode)
            item = FORMS.get(name)
            if item is None:
                raise ValueError('Unknown human form; use admin menu')
            label, _, view, section, global_form = item
            if global_form:
                if not installation:
                    raise PermissionError('This form requires installation administrator mode')
                url = '/admin?' + urlencode({'view': view})
                scope = 'installation'
            else:
                target = self._organization(connection, actor, mode, org)
                url = '/org-admin?' + urlencode({'org': target['slug'], 'view': view, 'section': section})
                scope = target['slug']
            return {'label': label, 'scope': scope, 'url': url, 'human_only': True,
                    'message': 'The human opens this authenticated form. Do not inspect its inputs or ask for credential values.'}

    def prepare(self, actor_id, section_name, changes, mode='org-admin', org=None, source_session=''):
        if not isinstance(source_session, str) or len(source_session) > 128:
            raise ValueError('Invalid administrative session')
        with self.connection(write=True) as connection:
            actor = self._actor(connection, actor_id)
            installation = self._mode(actor, mode)
            target = self._organization(connection, actor, mode, org)
            if target['status'] == 'suspended':
                raise PermissionError('This organization is suspended')
            _, differences = propose_config(section_name, target['config'], changes, installation)
            now = int(self.clock())
            proposal = {'id': 'adm_' + secrets.token_hex(16), 'organization': self._identity(target),
                        'mode': mode, 'section': section_name, 'changes': differences,
                        'impact': SECTIONS[section_name].impact, 'created_at': now,
                        'expires_at': now + PROPOSAL_TTL}
            fingerprint = digest(encoded(proposal))
            connection.execute(f'''INSERT INTO {self.prefix}admin_changes
                (id, actor_id, organization_id, mode, section, source_session, proposal,
                 proposal_digest, state_hash, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (proposal['id'], actor_id, target['id'], mode, section_name, source_session,
                 encoded(proposal), fingerprint, self._state_hash(target), now, proposal['expires_at']))
            return dict(proposal, digest=fingerprint, status='pending',
                        review_url='/admin-review?' + urlencode({'change': proposal['id']}))

    def _owned(self, connection, actor_id, change_id):
        actor = self._actor(connection, actor_id)
        row = connection.execute(f'SELECT * FROM {self.prefix}admin_changes WHERE id=? AND actor_id=?',
                                 (change_id, actor_id)).fetchone()
        if row is None:
            raise PermissionError('Administrative proposal is unavailable')
        stored = dict(row)
        proposal = json.loads(stored['proposal'])
        if not hmac.compare_digest(digest(encoded(proposal)), stored['proposal_digest']):
            raise ValueError('Administrative proposal integrity check failed')
        target = self._organization(connection, actor, stored['mode'], proposal['organization']['slug'])
        if target['id'] != stored['organization_id']:
            raise ValueError('Organization identity changed; prepare a new proposal')
        return stored, proposal, target

    def _status(self, stored, target):
        if stored['status'] != 'pending':
            return stored['status']
        if stored['expires_at'] <= self.clock():
            return 'expired'
        if self._state_hash(target) != stored['state_hash']:
            return 'stale'
        return 'pending'

    def get(self, actor_id, change_id):
        with self.connection() as connection:
            stored, proposal, target = self._owned(connection, actor_id, change_id)
            return dict(proposal, digest=stored['proposal_digest'], status=self._status(stored, target),
                        completed_at=stored['completed_at'],
                        review_url='/admin-review?' + urlencode({'change': change_id}))

    def human_review(self, actor_id, change_id):
        """Called only by the human review route, never by an agent-facing command."""
        with self.connection(write=True) as connection:
            stored, proposal, target = self._owned(connection, actor_id, change_id)
            status = self._status(stored, target)
            if status != 'pending':
                raise ValueError(f'This proposal is {status}; prepare a new proposal')
            nonce = secrets.token_urlsafe(32)
            expiry = min(stored['expires_at'], int(self.clock()) + REVIEW_TTL)
            connection.execute(f'''UPDATE {self.prefix}admin_changes
                SET review_nonce_hash=?, review_expires_at=? WHERE id=?''', (digest(nonce), expiry, change_id))
            return dict(proposal, digest=stored['proposal_digest'], status=status,
                        review_nonce=nonce, review_expires_at=expiry)

    def approve(self, actor_id, change_id, fingerprint, acknowledged_fields, *, review_nonce=None, source_session=None):
        """Trusted human route or direct-reply controller only; no shell handler calls this.

        A browser must return its one-use review nonce. A direct human reply must
        match the exact proposal already displayed in that owned LEGATUS session.
        """
        with self.connection(write=True) as connection:
            stored, proposal, target = self._owned(connection, actor_id, change_id)
            status = self._status(stored, target)
            if status != 'pending':
                raise ValueError(f'This proposal is {status}; nothing was changed')
            if not isinstance(fingerprint, str) or not hmac.compare_digest(fingerprint, stored['proposal_digest']):
                raise ValueError('The reviewed proposal changed; nothing was applied')
            expected = [item['field'] for item in proposal['changes']]
            if (not isinstance(acknowledged_fields, list)
                    or not all(isinstance(item, str) for item in acknowledged_fields)
                    or sorted(acknowledged_fields) != sorted(expected)):
                raise ValueError('Every changed option must be acknowledged')
            if source_session is not None:
                if not source_session or source_session != stored['source_session']:
                    raise PermissionError('This approval belongs to another LEGATUS session')
            elif (not isinstance(review_nonce, str) or not stored['review_nonce_hash']
                  or not stored['review_expires_at'] or stored['review_expires_at'] <= self.clock()
                  or not hmac.compare_digest(digest(review_nonce), stored['review_nonce_hash'])):
                raise PermissionError('Open the human review form before approving')
            changes = {item['field']: item['after'] for item in proposal['changes']}
            updated, differences = propose_config(stored['section'], target['config'], changes, stored['mode'] == 'admin')
            if differences != proposal['changes']:
                raise ValueError('The effective changes differ from the review; prepare a new proposal')
            now = int(self.clock())
            connection.execute(f'UPDATE {self.prefix}organizations SET config=?, updated_at=? WHERE id=?',
                               (encoded(updated), now, target['id']))
            connection.execute(f'''UPDATE {self.prefix}admin_changes
                SET status='applied', completed_at=?, review_nonce_hash=NULL, review_expires_at=NULL
                WHERE id=?''', (now, change_id))
            return dict(proposal, digest=stored['proposal_digest'], status='applied', completed_at=now)

    def reject(self, actor_id, change_id):
        with self.connection(write=True) as connection:
            stored, proposal, target = self._owned(connection, actor_id, change_id)
            if stored['status'] == 'applied':
                raise ValueError('An applied proposal cannot be rejected')
            now = int(self.clock())
            connection.execute(f'''UPDATE {self.prefix}admin_changes
                SET status='rejected', completed_at=?, review_nonce_hash=NULL, review_expires_at=NULL
                WHERE id=?''', (now, change_id))
            return dict(proposal, status='rejected', completed_at=now)
