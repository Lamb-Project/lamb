"""LambDatabaseManager.get_user_profile on a small world built with the app's own methods (#611).

Pins the exact profile, its counts and what it leaves out before the database manager is
split into a package of mixins. Timestamps are fixed once the world is built, chosen so
that every ORDER BY in the method gives a different order than insertion would.

What a profile aggregates: the user and their organization role; owned assistants
(by owner email, with a published flag), knowledge bases (kb_registry, by user id),
rubrics and prompt templates (by owner email); assistants shared with the user; and the
knowledge bases, templates and public rubrics other members share in the user's own
organization. Libraries, chats and API keys are not part of it.
"""
import logging
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from passlib.context import CryptContext

import config
from lamb.database_manager import LambDatabaseManager
from lamb.evaluaitor.rubric_database import RubricDatabaseManager
from lamb.lamb_classes import Assistant

# The Open WebUI tables the user mirror writes to, so that creating users stays local.
OWI_SCHEMA = '''
    CREATE TABLE user (id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
        role TEXT NOT NULL, profile_image_url TEXT NOT NULL, api_key TEXT,
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, last_active_at INTEGER NOT NULL,
        settings TEXT, info TEXT, oauth_sub TEXT);
    CREATE TABLE auth (id TEXT PRIMARY KEY, email TEXT NOT NULL, password TEXT NOT NULL, active INTEGER NOT NULL);
'''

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
def db(tmp_path, monkeypatch):
    """A fresh LAMB database and a local Open WebUI mirror database: no network, no shared state."""
    owi = tmp_path / 'owi'
    owi.mkdir()
    with closing(sqlite3.connect(owi / 'webui.db')) as conn:
        conn.executescript(OWI_SCHEMA)
    monkeypatch.setenv('OWI_PATH', str(owi))
    # bcrypt at 12 rounds costs about a quarter of a second per hash, two per creator; a profile
    # never reads password hashes. Not raising: a renamed context only makes the tests slower.
    fast = CryptContext(schemes=['bcrypt'], bcrypt__rounds=4)
    monkeypatch.setattr('lamb.auth.pwd_context', fast, raising=False)
    monkeypatch.setattr('lamb.owi_bridge.owi_users.pwd_context', fast, raising=False)
    monkeypatch.setattr(config, 'LAMB_DB_PATH', str(tmp_path / 'lamb'))
    monkeypatch.setattr(config, 'OWI_ADMIN_EMAIL', 'owi-admin@profile.test')
    monkeypatch.setattr(config, 'OWI_ADMIN_NAME', 'Open WebUI administrator')
    monkeypatch.setattr(config, 'OWI_ADMIN_PASSWORD', 'owi-admin-password')
    monkeypatch.setattr(LambDatabaseManager, '_system_org_initialized', False)
    monkeypatch.setattr(LambDatabaseManager, '_ready_databases', set())
    monkeypatch.setattr(LambDatabaseManager, 'ensure_system_admin', lambda self, system_org_id, recover=False: None)
    return LambDatabaseManager()


def add_assistant(db, organization_id, owner, name, description):
    assistant_id = db.add_assistant(Assistant(
        organization_id=organization_id, name=name, description=description, owner=owner,
        api_callback='{}', system_prompt='', prompt_template='', pre_retrieval_endpoint='',
        post_retrieval_endpoint='', RAG_endpoint='', RAG_Top_k=3, RAG_collections=''))
    assert assistant_id
    return assistant_id


def add_template(db, organization_id, owner_email, name, description, shared):
    template_id = db.create_prompt_template({
        'organization_id': organization_id, 'owner_email': owner_email, 'name': name, 'description': description})
    assert template_id
    if shared:
        assert db.toggle_template_sharing(template_id, owner_email, True)
    return template_id


def run(db, sql, params):
    with closing(db.get_connection()) as conn, conn:
        assert conn.execute(sql.format(tp=db.table_prefix), params).rowcount == 1


@pytest.fixture
def world(db):
    """Organizations A and B next to the system one, and four creators.

    Ana (A, admin) is the user under test. Bob (A, member) and Dave (A, LTI creator)
    share with her; Carol (B, disabled) shares only inside B.
    """
    w = SimpleNamespace()
    system = db.get_organization_by_slug('lamb')
    w.system, w.system_name = system['id'], system['name']
    w.org_a = db.create_organization('profile-a', 'Profile A')
    w.org_b = db.create_organization('profile-b', 'Profile B')
    w.ana = db.create_creator_user('ana@profile.test', 'Ana', 'ana-password', organization_id=w.org_a)
    w.bob = db.create_creator_user('bob@profile.test', 'Bob', 'bob-password', organization_id=w.org_a)
    w.carol = db.create_creator_user('carol@profile.test', 'Carol', 'carol-password', organization_id=w.org_b)
    w.dave = db.create_lti_creator_user(w.org_a, 'lms-dave', 'dave@profile.test', 'Dave')
    assert all((w.org_a, w.org_b, w.ana, w.bob, w.carol, w.dave))
    assert db.assign_organization_role(w.org_a, w.ana, 'admin')
    assert db.assign_organization_role(w.org_a, w.bob, 'member')
    assert db.disable_user(w.carol)

    # Assistants. Only a publication with a real consumer name counts as published.
    w.ana_published = add_assistant(db, w.org_a, 'ana@profile.test', 'Ana published', 'Published to the LMS')
    w.ana_draft = add_assistant(db, w.org_a, 'ana@profile.test', 'Ana draft', 'Not published')
    w.ana_nameless = add_assistant(db, w.org_a, 'ana@profile.test', 'Ana nameless', 'Publication without a consumer name')
    w.ana_legacy = add_assistant(db, w.org_a, 'ana@profile.test', 'Ana legacy', "Publication named 'null'")
    assert db.publish_assistant(w.ana_published, 'Ana published', 'ana@profile.test', 'g1', 'Group 1', 'ana-published')
    assert db.publish_assistant(w.ana_nameless, 'Ana nameless', 'ana@profile.test', 'g2', 'Group 2', None)
    assert db.publish_assistant(w.ana_legacy, 'Ana legacy', 'ana@profile.test', 'g3', 'Group 3', 'null')
    w.bob_tutor = add_assistant(db, w.org_a, 'bob@profile.test', 'Bob tutor', 'Shared with Ana, published')
    w.bob_grader = add_assistant(db, w.org_a, 'bob@profile.test', 'Bob grader', 'Shared with Ana')
    w.bob_for_dave = add_assistant(db, w.org_a, 'bob@profile.test', 'Bob for Dave', 'Shared with Dave only')
    w.carol_assistant = add_assistant(db, w.org_b, 'carol@profile.test', 'Carol assistant', 'Organization B')
    assert db.publish_assistant(w.bob_tutor, 'Bob tutor', 'bob@profile.test', 'g4', 'Group 4', 'bob-tutor')
    assert db.share_assistant(w.bob_tutor, w.ana, w.bob)
    assert db.share_assistant(w.bob_grader, w.ana, w.bob)
    assert db.share_assistant(w.bob_for_dave, w.dave, w.bob)

    # Knowledge bases in the registry.
    w.kb_ana_private = db.register_kb('kb-ana-private', 'Ana private KB', w.ana, w.org_a)
    w.kb_ana_shared = db.register_kb('kb-ana-shared', 'Ana shared KB', w.ana, w.org_a)
    assert db.toggle_kb_sharing('kb-ana-shared', True)
    w.kb_bob_shared = db.register_kb('kb-bob-shared', 'Bob shared KB', w.bob, w.org_a, is_shared=True)
    w.kb_bob_private = db.register_kb('kb-bob-private', 'Bob private KB', w.bob, w.org_a)
    w.kb_dave_shared = db.register_kb('kb-dave-shared', 'Dave shared KB', w.dave, w.org_a, is_shared=True)
    w.kb_carol_shared = db.register_kb('kb-carol-shared', 'Carol shared KB', w.carol, w.org_b, is_shared=True)

    # Rubrics, through the evaluator's own store.
    store = RubricDatabaseManager.__new__(RubricDatabaseManager)
    store.db_manager = db

    def rubric(title, description, owner_email, organization_id, public):
        return store.create_rubric({'title': title, 'description': description}, owner_email, organization_id,
                                   is_public=public)

    w.rubric_ana_public = rubric('Ana public rubric', 'Public in A', 'ana@profile.test', w.org_a, True)
    w.rubric_ana_private = rubric('Ana private rubric', 'Ana only', 'ana@profile.test', w.org_a, False)
    w.rubric_bob_public = rubric('Bob public rubric', 'Public in A', 'bob@profile.test', w.org_a, True)
    w.rubric_bob_private = rubric('Bob private rubric', 'Bob only', 'bob@profile.test', w.org_a, False)
    w.rubric_dave_public = rubric('Dave public rubric', 'Public in A', 'dave@profile.test', w.org_a, True)
    w.rubric_carol_public = rubric('Carol public rubric', 'Public in B', 'carol@profile.test', w.org_b, True)

    # Prompt templates.
    w.template_ana_shared = add_template(db, w.org_a, 'ana@profile.test', 'Ana shared template', 'Shared in A', True)
    w.template_ana_private = add_template(db, w.org_a, 'ana@profile.test', 'Ana private template', 'Ana only', False)
    w.template_bob_shared = add_template(db, w.org_a, 'bob@profile.test', 'Bob shared template', 'Shared in A', True)
    w.template_bob_private = add_template(db, w.org_a, 'bob@profile.test', 'Bob private template', 'Bob only', False)
    w.template_dave_shared = add_template(db, w.org_a, 'dave@profile.test', 'Dave shared template', 'Shared in A', True)
    w.template_carol_shared = add_template(db, w.org_b, 'carol@profile.test', 'Carol shared template', 'Shared in B', True)

    # Ana's own resources that a profile does not aggregate.
    assert db.create_library('library-ana', 'Ana library', w.ana, w.org_a) == 'library-ana'
    assert db.create_lamb_chat('chat-ana', w.ana, w.ana_draft, 'Ana chat')
    assert db.create_api_key('a' * 64, 'lamb_ana', w.ana, w.org_a, label='Ana key')

    # Fixed timestamps: (table, row id, created_at, updated_at).
    for table, row_id, created_at, updated_at in (
            ('Creator_users', w.ana, 11, 12), ('Creator_users', w.bob, 21, 22),
            ('Creator_users', w.carol, 31, 32), ('Creator_users', w.dave, 41, 42),
            ('assistants', w.ana_published, 110, 111), ('assistants', w.ana_nameless, 120, 121),
            ('assistants', w.ana_draft, 130, 131), ('assistants', w.ana_legacy, 140, 141),
            ('kb_registry', w.kb_ana_shared, 300, 390), ('kb_registry', w.kb_ana_private, 310, 311),
            ('kb_registry', w.kb_bob_shared, 320, 380), ('kb_registry', w.kb_dave_shared, 330, 370),
            ('rubrics', w.rubric_ana_private['id'], 410, 411), ('rubrics', w.rubric_ana_public['id'], 420, 421),
            ('rubrics', w.rubric_bob_public['id'], 430, 480), ('rubrics', w.rubric_dave_public['id'], 440, 470),
            ('prompt_templates', w.template_ana_private, 510, 511), ('prompt_templates', w.template_ana_shared, 520, 521),
            ('prompt_templates', w.template_bob_shared, 530, 580), ('prompt_templates', w.template_dave_shared, 540, 570)):
        run(db, f'UPDATE {{tp}}{table} SET created_at = ?, updated_at = ? WHERE id = ?', (created_at, updated_at, row_id))
    for assistant_id, user_id, shared_at in ((w.bob_tutor, w.ana, 220), (w.bob_grader, w.ana, 210),
                                             (w.bob_for_dave, w.dave, 230)):
        run(db, 'UPDATE {tp}assistant_shares SET shared_at = ? WHERE assistant_id = ? AND shared_with_user_id = ?',
            (shared_at, assistant_id, user_id))
    return w


def typed(value):
    """Compare booleans as booleans: True == 1 in Python, but the API sends true, not 1."""
    if isinstance(value, dict):
        return {key: typed(item) for key, item in value.items()}
    if isinstance(value, list):
        return [typed(item) for item in value]
    return ('bool', value) if isinstance(value, bool) else value


def totals(profile):
    """The counts of a profile, without the items."""
    return {side: {kind: {key: count for key, count in section.items() if key != 'items'}
                   for kind, section in profile[side].items()}
            for side in ('owned', 'shared_with_me')}


def test_profile_has_exactly_the_users_own_resources_and_those_shared_with_them(db, world):
    w = world
    bob = {'owner_name': 'Bob', 'owner_email': 'bob@profile.test'}
    dave = {'owner_name': 'Dave', 'owner_email': 'dave@profile.test'}
    expected = {
        'user': {'id': w.ana, 'email': 'ana@profile.test', 'name': 'Ana', 'user_type': 'creator', 'enabled': True,
                 'auth_provider': 'password', 'lti_user_id': None, 'created_at': 11, 'updated_at': 12},
        'organization': {'id': w.org_a, 'name': 'Profile A', 'slug': 'profile-a', 'is_system': False, 'role': 'admin'},
        'owned': {
            'assistants': {'total': 4, 'published': 1, 'items': [  # newest first
                {'id': w.ana_legacy, 'name': 'Ana legacy', 'description': "Publication named 'null'",
                 'created_at': 140, 'updated_at': 141, 'published': False},
                {'id': w.ana_draft, 'name': 'Ana draft', 'description': 'Not published',
                 'created_at': 130, 'updated_at': 131, 'published': False},
                {'id': w.ana_nameless, 'name': 'Ana nameless', 'description': 'Publication without a consumer name',
                 'created_at': 120, 'updated_at': 121, 'published': False},
                {'id': w.ana_published, 'name': 'Ana published', 'description': 'Published to the LMS',
                 'created_at': 110, 'updated_at': 111, 'published': True},
            ]},
            'knowledge_bases': {'total': 2, 'shared': 1, 'items': [  # newest first
                {'id': w.kb_ana_private, 'kb_id': 'kb-ana-private', 'kb_name': 'Ana private KB', 'is_shared': False,
                 'created_at': 310, 'updated_at': 311},
                {'id': w.kb_ana_shared, 'kb_id': 'kb-ana-shared', 'kb_name': 'Ana shared KB', 'is_shared': True,
                 'created_at': 300, 'updated_at': 390},
            ]},
            'rubrics': {'total': 2, 'public': 1, 'items': [  # newest first
                {'id': w.rubric_ana_public['id'], 'rubric_id': w.rubric_ana_public['rubric_id'],
                 'title': 'Ana public rubric', 'description': 'Public in A', 'is_public': True,
                 'created_at': 420, 'updated_at': 421},
                {'id': w.rubric_ana_private['id'], 'rubric_id': w.rubric_ana_private['rubric_id'],
                 'title': 'Ana private rubric', 'description': 'Ana only', 'is_public': False,
                 'created_at': 410, 'updated_at': 411},
            ]},
            'templates': {'total': 2, 'shared': 1, 'items': [  # newest first
                {'id': w.template_ana_shared, 'name': 'Ana shared template', 'description': 'Shared in A',
                 'is_shared': True, 'created_at': 520, 'updated_at': 521},
                {'id': w.template_ana_private, 'name': 'Ana private template', 'description': 'Ana only',
                 'is_shared': False, 'created_at': 510, 'updated_at': 511},
            ]},
        },
        'shared_with_me': {
            'assistants': {'total': 2, 'items': [  # most recently shared first
                {'id': w.bob_tutor, 'name': 'Bob tutor', 'description': 'Shared with Ana, published',
                 'shared_at': 220, **bob},
                {'id': w.bob_grader, 'name': 'Bob grader', 'description': 'Shared with Ana', 'shared_at': 210, **bob},
            ]},
            'knowledge_bases': {'total': 2, 'items': [  # most recently updated first
                {'id': w.kb_bob_shared, 'kb_id': 'kb-bob-shared', 'kb_name': 'Bob shared KB', 'created_at': 320, **bob},
                {'id': w.kb_dave_shared, 'kb_id': 'kb-dave-shared', 'kb_name': 'Dave shared KB', 'created_at': 330,
                 **dave},
            ]},
            'rubrics': {'total': 2, 'items': [  # most recently updated first
                {'id': w.rubric_bob_public['id'], 'rubric_id': w.rubric_bob_public['rubric_id'],
                 'title': 'Bob public rubric', 'description': 'Public in A', 'created_at': 430, **bob},
                {'id': w.rubric_dave_public['id'], 'rubric_id': w.rubric_dave_public['rubric_id'],
                 'title': 'Dave public rubric', 'description': 'Public in A', 'created_at': 440, **dave},
            ]},
            'templates': {'total': 2, 'items': [  # most recently updated first
                {'id': w.template_bob_shared, 'name': 'Bob shared template', 'description': 'Shared in A',
                 'created_at': 530, **bob},
                {'id': w.template_dave_shared, 'name': 'Dave shared template', 'description': 'Shared in A',
                 'created_at': 540, **dave},
            ]},
        },
    }
    assert typed(db.get_user_profile(w.ana)) == typed(expected)


def test_counts_are_relative_to_the_user_and_shares_stay_inside_the_organization(db, world):
    w = world
    assert totals(db.get_user_profile(w.bob)) == {
        'owned': {'assistants': {'total': 3, 'published': 1}, 'knowledge_bases': {'total': 2, 'shared': 1},
                  'rubrics': {'total': 2, 'public': 1}, 'templates': {'total': 2, 'shared': 1}},
        'shared_with_me': {'assistants': {'total': 0}, 'knowledge_bases': {'total': 2},
                           'rubrics': {'total': 2}, 'templates': {'total': 2}},
    }
    assert totals(db.get_user_profile(w.dave)) == {
        'owned': {'assistants': {'total': 0, 'published': 0}, 'knowledge_bases': {'total': 1, 'shared': 1},
                  'rubrics': {'total': 1, 'public': 1}, 'templates': {'total': 1, 'shared': 1}},
        'shared_with_me': {'assistants': {'total': 1}, 'knowledge_bases': {'total': 2},
                           'rubrics': {'total': 2}, 'templates': {'total': 2}},
    }
    # Carol's organization shares only her own resources, so nothing is shared with her.
    assert totals(db.get_user_profile(w.carol)) == {
        'owned': {'assistants': {'total': 1, 'published': 0}, 'knowledge_bases': {'total': 1, 'shared': 1},
                  'rubrics': {'total': 1, 'public': 1}, 'templates': {'total': 1, 'shared': 1}},
        'shared_with_me': {'assistants': {'total': 0}, 'knowledge_bases': {'total': 0},
                           'rubrics': {'total': 0}, 'templates': {'total': 0}},
    }


def test_user_and_organization_sections(db, world):
    w = world
    dave = db.get_user_profile(w.dave)
    assert typed(dave['user']) == typed({
        'id': w.dave, 'email': 'dave@profile.test', 'name': 'Dave', 'user_type': 'creator', 'enabled': True,
        'auth_provider': 'lti_creator', 'lti_user_id': 'lms-dave', 'created_at': 41, 'updated_at': 42})
    assert typed(dave['organization']) == typed(
        {'id': w.org_a, 'name': 'Profile A', 'slug': 'profile-a', 'is_system': False, 'role': 'member'})
    carol = db.get_user_profile(w.carol)
    assert carol['user']['enabled'] is False
    assert carol['organization'] == {'id': w.org_b, 'name': 'Profile B', 'slug': 'profile-b', 'is_system': False,
                                     'role': None}
    sam = db.create_creator_user('sam@profile.test', 'Sam', 'sam-password')  # no organization: the system one
    assert typed(db.get_user_profile(sam)['organization']) == typed(
        {'id': w.system, 'name': w.system_name, 'slug': 'lamb', 'is_system': True, 'role': None})


def test_user_without_organization_gets_direct_shares_only(db, world):
    run(db, 'UPDATE {tp}Creator_users SET organization_id = NULL WHERE id = ?', (world.dave,))
    profile = db.get_user_profile(world.dave)
    assert profile['organization'] is None
    assert totals(profile) == {
        'owned': {'assistants': {'total': 0, 'published': 0}, 'knowledge_bases': {'total': 1, 'shared': 1},
                  'rubrics': {'total': 1, 'public': 1}, 'templates': {'total': 1, 'shared': 1}},
        'shared_with_me': {'assistants': {'total': 1}, 'knowledge_bases': {'total': 0},
                           'rubrics': {'total': 0}, 'templates': {'total': 0}},
    }
    assert [item['name'] for item in profile['shared_with_me']['assistants']['items']] == ['Bob for Dave']


def test_unknown_user_has_no_profile(db, world, db_errors):
    assert db.get_user_profile(world.dave + 1000) is None
    assert db_errors() == [], 'an unknown user is not a database failure'


def test_database_error_gives_no_profile_and_is_logged(db, world, db_errors):
    with closing(db.get_connection()) as conn:
        conn.execute(f'ALTER TABLE {db.table_prefix}rubrics RENAME TO {db.table_prefix}rubrics_elsewhere')
    assert db.get_user_profile(world.ana) is None
    assert any(f'no such table: {db.table_prefix}rubrics' in message for message in db_errors())


def test_unreachable_database_gives_no_profile_and_is_logged(db, world, tmp_path, db_errors):
    db.db_path = str(tmp_path / 'missing' / 'lamb_v4.db')
    assert db.get_user_profile(world.ana) is None
    assert any('unable to open database file' in message for message in db_errors())
