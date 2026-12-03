"""Administrative approval invariants against real isolated SQLite databases."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
from types import SimpleNamespace

import pytest

from lamb.admin.catalog import Field, SECTIONS, project, propose_config
from lamb.admin.store import Store, encoded, migrate


@pytest.fixture
def fixture(tmp_path):
    filename = tmp_path / 'administration.db'
    db = SimpleNamespace(table_prefix='unit_', get_connection=lambda: sqlite3.connect(filename, timeout=5))
    clock = [1000]
    with db.get_connection() as connection:
        connection.executescript('''
            CREATE TABLE unit_organizations (id INTEGER PRIMARY KEY, slug TEXT UNIQUE, name TEXT,
                is_system INTEGER, status TEXT, config TEXT, updated_at INTEGER);
            CREATE TABLE unit_Creator_users (id INTEGER PRIMARY KEY, organization_id INTEGER,
                enabled INTEGER, role TEXT, user_type TEXT);
            CREATE TABLE unit_organization_roles (organization_id INTEGER, user_id INTEGER, role TEXT);
        ''')
        migrate(connection.cursor(), db.table_prefix)
        config = {
            'features': {'api_access': False, 'signup_key': 'SECRET_SIGNUP'},
            'setups': {'default': {'providers': {
                'openai': {'api_key': 'SECRET_PROVIDER', 'models': ['model-a'],
                           'default_model': 'model-a', 'enabled': True},
            }}},
            'kb_server': {'api_key': 'SECRET_KB'},
            'moodle': {'enabled': True, 'base_url': 'https://campus.example.test',
                       'mode': 'readonly', 'write_groups': [], 'allow_grade_write': False},
            'future_extension': {'private_token': 'SECRET_UNKNOWN'},
        }
        connection.executemany('INSERT INTO unit_organizations VALUES (?, ?, ?, ?, ?, ?, 1)', [
            (1, 'lamb', 'System', 1, 'active', encoded(config)),
            (2, 'science', 'Science', 0, 'active', encoded(config)),
            (3, 'arts', 'Arts', 0, 'active', encoded(config)),
        ])
        connection.executemany('INSERT INTO unit_Creator_users VALUES (?, ?, ?, ?, ?)', [
            (1, 1, 1, 'admin', 'creator'), (2, 2, 1, 'user', 'creator'),
            (3, 3, 1, 'user', 'creator'), (4, 2, 1, 'user', 'creator'),
            (5, 2, 1, 'admin', 'creator'), (6, 2, 1, 'user', 'end_user'),
        ])
        connection.executemany('INSERT INTO unit_organization_roles VALUES (?, ?, ?)',
                               [(1, 1, 'admin'), (2, 2, 'admin'), (3, 3, 'owner'),
                                (2, 4, 'member'), (2, 5, 'member'), (2, 6, 'admin')])
    return SimpleNamespace(db=db, store=Store(db, clock=lambda: clock[0]), clock=clock, config=config)


def prepare(fixture, **kwargs):
    return fixture.store.prepare(2, 'creator-api', {'enabled': True}, **kwargs)


def configuration(fixture, organization=2):
    with fixture.db.get_connection() as connection:
        return json.loads(connection.execute('SELECT config FROM unit_organizations WHERE id=?', (organization,)).fetchone()[0])


def approve(fixture, proposal, **overrides):
    review = fixture.store.human_review(2, proposal['id'])
    arguments = dict(actor_id=2, change_id=proposal['id'], fingerprint=proposal['digest'],
                     acknowledged_fields=[row['field'] for row in proposal['changes']],
                     review_nonce=review['review_nonce'])
    arguments.update(overrides)
    return fixture.store.approve(**arguments)


def test_menu_is_scoped_and_contains_no_secret(fixture):
    menu = fixture.store.menu(2)
    assert [org['slug'] for org in menu['organizations']] == ['science']
    assert menu['mode'] == 'org-admin'
    assert not any(item['id'] == 'organization-limits' for item in menu['settings'])
    assert not any(item['id'] == 'system-roles' for item in menu['human_forms'])
    assert len(fixture.store.menu(1, 'admin')['organizations']) == 3
    assert 'SECRET_' not in encoded(menu)


def test_human_selected_session_modes_use_current_roles_and_scope(fixture):
    from lamb.admin.session import context_for
    assert context_for(2, {'mode': 'org-admin'}, fixture.store) == {'mode': 'org-admin', 'org': 'science'}
    assert context_for(1, {'mode': 'admin'}, fixture.store) == {'mode': 'admin', 'org': None}
    assert context_for(1, {'mode': 'org-admin', 'org': 'lamb'}, fixture.store)['org'] == 'lamb'
    for selection in [{'mode': 'admin'}, {'mode': 'org-admin', 'org': 'arts'}]:
        with pytest.raises(PermissionError):
            context_for(2, selection, fixture.store)
    for selection in [None, [], {'mode': []}, {'mode': 'admin', 'api_key': 'SECRET_VALUE'}, {'mode': 'org-admin', 'org': '../lamb'}]:
        with pytest.raises(ValueError):
            context_for(2, selection, fixture.store)


@pytest.mark.parametrize('section,changes,actor,mode', [
    ('models', {'openai_models': ['model-a', 'model-b'], 'openai_default_model': 'model-b'}, 2, 'org-admin'),
    ('assistant-defaults', {'system_prompt': 'Guide the learner', 'rag_top_k': 7}, 2, 'org-admin'),
    ('agent', {'provider': 'openai', 'model': 'model-a'}, 2, 'org-admin'),
    ('organization-limits', {'max_assistants': 30}, 1, 'admin'),
    ('organization-features', {'rag_enabled': False}, 1, 'admin'),
])
def test_each_additional_settings_area_writes_only_the_reviewed_values(fixture, section, changes, actor, mode):
    proposal = fixture.store.prepare(actor, section, changes, mode=mode, org='science')
    review = fixture.store.human_review(actor, proposal['id'])
    fixture.store.approve(actor, proposal['id'], proposal['digest'],
                          [row['field'] for row in proposal['changes']], review_nonce=review['review_nonce'])
    values = fixture.store.read(actor, section, mode=mode, org='science')['values']
    assert all(values[key] == value for key, value in changes.items())
    assert configuration(fixture)['future_extension'] == fixture.config['future_extension']
    assert 'SECRET_' not in encoded(proposal)


@pytest.mark.parametrize('table', ['organizations', 'Creator_users'])
def test_proposals_do_not_block_existing_account_or_organization_deletion(fixture, table):
    prepare(fixture)
    with fixture.db.get_connection() as connection:
        connection.execute('PRAGMA foreign_keys=ON')
        connection.execute(f'DELETE FROM unit_{table} WHERE id=2')
        assert connection.execute('SELECT COUNT(*) FROM unit_admin_changes').fetchone()[0] == 0


@pytest.mark.parametrize('actor', [4, 5, 6, 99])
def test_creator_end_user_and_admin_outside_system_org_are_denied(fixture, actor):
    with pytest.raises(PermissionError):
        fixture.store.menu(actor)


def test_org_id_and_mode_cannot_expand_authority(fixture):
    with pytest.raises(PermissionError):
        fixture.store.read(2, 'creator-api', org='arts')
    with pytest.raises(PermissionError):
        fixture.store.menu(2, 'admin')
    with pytest.raises(PermissionError):
        fixture.store.prepare(2, 'organization-limits', {'storage_gb': 20})
    with pytest.raises(ValueError, match='explicitly'):
        fixture.store.prepare(1, 'creator-api', {'enabled': True}, mode='admin')
    assert fixture.store.prepare(1, 'creator-api', {'enabled': True}, mode='admin', org='lamb')['organization']['is_system']


def test_all_reads_are_explicit_projections(fixture):
    for section in SECTIONS.values():
        assert 'SECRET_' not in encoded(project(section, fixture.config))
    proposal = prepare(fixture)
    assert 'SECRET_' not in encoded(proposal)
    with fixture.db.get_connection() as connection:
        stored = connection.execute('SELECT proposal FROM unit_admin_changes').fetchone()[0]
        assert 'SECRET_' not in stored


def test_prepare_changes_nothing_and_exact_approval_preserves_unrelated_secrets(fixture):
    proposal = prepare(fixture)
    assert proposal['changes'] == [{'field': 'enabled', 'label': 'Creators may issue personal API keys',
                                   'before': False, 'after': True}]
    assert configuration(fixture) == fixture.config
    receipt = approve(fixture, proposal)
    expected = json.loads(encoded(fixture.config))
    expected['features']['api_access'] = True
    assert configuration(fixture) == expected
    assert receipt['status'] == 'applied'
    assert fixture.store.get(2, proposal['id'])['status'] == 'applied'
    assert 'SECRET_' not in encoded(receipt)


@pytest.mark.parametrize('changes', [
    {'api_key': 'SECRET_REJECT'}, {'enabled': 'true'}, {'enabled': 1},
    {'enabled': True, 'config': {'api_key': 'SECRET_REJECT'}}, {},
])
def test_rejected_fields_never_write_or_echo_the_value(fixture, changes):
    with pytest.raises(ValueError) as error:
        fixture.store.prepare(2, 'creator-api', changes)
    assert 'SECRET_' not in str(error.value)
    assert configuration(fixture) == fixture.config


def test_every_changed_field_requires_acknowledgment(fixture):
    proposal = fixture.store.prepare(2, 'moodle', {'mode': 'full', 'write_groups': ['forum']})
    assert len(proposal['changes']) == 2
    with pytest.raises(ValueError, match='Every changed option'):
        approve(fixture, proposal, acknowledged_fields=['mode'])
    assert configuration(fixture) == fixture.config
    assert approve(fixture, proposal)['status'] == 'applied'


def test_nonce_and_digest_are_required_and_replay_is_refused(fixture):
    proposal = prepare(fixture)
    with pytest.raises(PermissionError):
        fixture.store.approve(2, proposal['id'], proposal['digest'], ['enabled'])
    with pytest.raises(ValueError, match='reviewed proposal'):
        approve(fixture, proposal, fingerprint='different')
    first = fixture.store.human_review(2, proposal['id'])
    second = fixture.store.human_review(2, proposal['id'])
    with pytest.raises(PermissionError):
        fixture.store.approve(2, proposal['id'], proposal['digest'], ['enabled'], review_nonce=first['review_nonce'])
    fixture.store.approve(2, proposal['id'], proposal['digest'], ['enabled'], review_nonce=second['review_nonce'])
    with pytest.raises(ValueError, match='applied'):
        fixture.store.approve(2, proposal['id'], proposal['digest'], ['enabled'], review_nonce=second['review_nonce'])


def test_direct_human_reply_is_bound_to_original_session(fixture):
    proposal = prepare(fixture, source_session='owned-session')
    with pytest.raises(PermissionError):
        fixture.store.approve(2, proposal['id'], proposal['digest'], ['enabled'], source_session='another-session')
    assert fixture.store.approve(2, proposal['id'], proposal['digest'], ['enabled'],
                                 source_session='owned-session')['status'] == 'applied'


def test_other_actor_cannot_read_or_approve(fixture):
    proposal = prepare(fixture)
    for actor in (1, 3):
        with pytest.raises(PermissionError):
            fixture.store.get(actor, proposal['id'])
        with pytest.raises(PermissionError):
            approve(fixture, proposal, actor_id=actor)


@pytest.mark.parametrize('statement', [
    "UPDATE unit_Creator_users SET enabled=0 WHERE id=2",
    "UPDATE unit_organization_roles SET role='member' WHERE user_id=2",
    "UPDATE unit_Creator_users SET organization_id=3 WHERE id=2",
])
def test_authority_is_rechecked_after_review(fixture, statement):
    proposal = prepare(fixture)
    review = fixture.store.human_review(2, proposal['id'])
    with fixture.db.get_connection() as connection:
        connection.execute(statement)
    with pytest.raises(PermissionError):
        fixture.store.approve(2, proposal['id'], proposal['digest'], ['enabled'], review_nonce=review['review_nonce'])
    assert configuration(fixture) == fixture.config


@pytest.mark.parametrize('change', ['config', 'name', 'status'])
def test_any_intervening_configuration_change_refuses_the_review(fixture, change):
    proposal = prepare(fixture)
    review = fixture.store.human_review(2, proposal['id'])
    value = 'Changed' if change == 'name' else 'suspended'
    if change == 'config':
        value = encoded(dict(fixture.config, unrelated='concurrent-value'))
    with fixture.db.get_connection() as connection:
        connection.execute(f'UPDATE unit_organizations SET {change}=? WHERE id=2', (value,))
    assert fixture.store.get(2, proposal['id'])['status'] == 'stale'
    with pytest.raises(ValueError, match='stale'):
        fixture.store.approve(2, proposal['id'], proposal['digest'], ['enabled'], review_nonce=review['review_nonce'])
    assert configuration(fixture)['features']['api_access'] is False


def test_expiry_and_rejection_do_not_write(fixture):
    proposal = prepare(fixture)
    fixture.clock[0] += 601
    assert fixture.store.get(2, proposal['id'])['status'] == 'expired'
    with pytest.raises(ValueError, match='expired'):
        approve(fixture, proposal)
    proposal = prepare(fixture)
    fixture.store.reject(2, proposal['id'])
    with pytest.raises(ValueError, match='rejected'):
        approve(fixture, proposal)
    assert configuration(fixture) == fixture.config


def test_atomic_consumption_under_concurrent_approval(fixture):
    proposal = prepare(fixture, source_session='session')
    def attempt(_):
        try:
            return fixture.store.approve(2, proposal['id'], proposal['digest'], ['enabled'], source_session='session')['status']
        except ValueError:
            return 'refused'
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == ['applied', 'refused']


def test_form_handoffs_have_no_values_and_retain_scope(fixture):
    form = fixture.store.form(2, 'providers')
    assert form['url'] == '/org-admin?org=science&view=settings&section=api'
    assert form['human_only'] is True
    with pytest.raises(PermissionError):
        fixture.store.form(2, 'providers', org='arts')
    with pytest.raises(PermissionError):
        fixture.store.form(2, 'system-roles')
    assert 'SECRET_' not in encoded(form)


@pytest.mark.parametrize('url', ['https://user:SECRET@host.test', 'https://host.test?token=SECRET',
                                'https://host.test#SECRET', 'https://host.test:99999', 'file:///tmp/x'])
def test_secret_bearing_or_malformed_urls_are_not_agent_fields(url):
    item = Field('Service URL', ('url',), 'url', '')
    with pytest.raises(ValueError) as error:
        item.validate(url)
    assert 'SECRET' not in str(error.value)


def test_normalized_values_and_dependencies_are_checked_before_review(fixture):
    with pytest.raises(ValueError, match='Disable write permissions'):
        propose_config('moodle', fixture.config, {'write_groups': ['forum']}, False)
    with pytest.raises(ValueError, match='default must be included'):
        propose_config('models', fixture.config, {'openai_models': []}, False)
    with pytest.raises(ValueError, match='nothing to approve'):
        propose_config('creator-api', fixture.config, {'enabled': False}, False)


def test_migration_is_idempotent(fixture):
    with fixture.db.get_connection() as connection:
        migrate(connection.cursor(), fixture.db.table_prefix)
        migrate(connection.cursor(), fixture.db.table_prefix)
    assert prepare(fixture)['status'] == 'pending'
