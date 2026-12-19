"""CSV exports follow the Creator and LTI boundaries, including activity-only instructors."""
import csv
import io
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from lamb import access_keys, auth, conversations, lti_router
from lamb.migrations import MigrationRunner
from lamb.services.chat_csv import COLUMNS, cell, disposition, timestamp
from tests.test_teacher_access import place  # real accounts, two activities and a Creator chat


DASH = '/lamb/v1/lti/dashboard/chats/export'
TEXT = '=SUM(1,1)\r\n"à é í ò ú ç l·l ñ"'
STAMP = 1789200000
DAY = datetime.fromtimestamp(STAMP).date().isoformat()
GRAPH = json.dumps({'history': {'currentId': 'latest', 'messages': {
    'origin': {'id': 'origin', 'role': 'system', 'content': 'private instructions'},
    'q': {'id': 'q', 'role': 'user', 'content': TEXT, 'timestamp': STAMP, 'parentId': 'origin'},
    'earlier': {'id': 'earlier', 'role': 'assistant', 'content': 'discarded', 'parentId': 'q',
                'timestamp': STAMP * 1000, 'model': '@formula'},
    'latest': {'id': 'latest', 'role': 'assistant', 'content': [{'type': 'text', 'text': 'answer'},
               {'type': 'image_url', 'image_url': {'url': 'data:binary'}}], 'parentId': 'q',
               'timestamp': '2026-09-11T12:15:00+02:00', 'model': 'class-model'}
}}})


def unpack(response):
    assert response.status_code == 200, response.text[:120]
    assert response.headers['content-type'].startswith('text/csv')
    assert 'no-store' in response.headers['cache-control']
    assert response.content.startswith(b'\xef\xbb\xbf')
    rows = csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'), newline=''))
    assert tuple(rows.fieldnames) == COLUMNS
    return list(rows)


def events(place):
    db = place['db']
    with closing(db.get_connection()) as c:
        return c.execute(f"""SELECT actor_user_id, actor_lti_user_id, target_type, target_id, details
            FROM {db.table_prefix}audit_log WHERE organization_id=? AND action='chat.export.csv' ORDER BY id""",
            (place['people']['owner'][0]['organization_id'],)).fetchall()


def creator(place, who='owner', **filters):
    return place['client'].get(f"/creator/analytics/assistant/{place['tutor']}/chats/export",
                               headers=place['people'][who][1], params=filters)


def dashboard(place, **filters):
    a = place['courses']['first course'][0]
    token = lti_router._create_dashboard_jwt(a, {'email': 'hidden@invalid', 'display_name': 'Teacher'}, 'lms-teacher')
    return place['client'].get(DASH, params={'token': token, 'resource_link_id': a['resource_link_id'], **filters})


@pytest.fixture(scope='module')
def lab(place):
    db, tutor = place['db'], place['tutor']
    p = db.table_prefix
    a = place['courses']['first course'][0]
    owner = place['people']['owner'][0]
    key = access_keys.for_activity(db, a['id'])
    with closing(db.get_connection()) as c, c:
        uid = c.execute(f'SELECT id FROM {p}lti_activity_users WHERE activity_id=?', (a['id'],)).fetchone()[0]
        for i in range(24):
            cid = conversations.new(c, p, key, tutor)
            c.execute(f'UPDATE {p}conversations SET chat=?,created_at=? WHERE id=?', (GRAPH, STAMP, cid))
            c.execute(f'INSERT INTO {p}activity_conversations VALUES (?,?,?,0,?)', (cid, uid, '+lab', STAMP))
            c.execute(f"""INSERT INTO {p}lamb_chats (id,user_id,assistant_id,title,created_at,updated_at,chat,archived)
                VALUES (?,?,?,?,?,?,?,0)""", (str(uuid4()), owner['id'], tutor, 'Creator only', STAMP, STAMP, GRAPH))
    return place


@pytest.mark.parametrize('lead', ['=', '+', '-', '@', '\t', '\r', '\n', '   ='])
def test_all_cells_resist_spreadsheet_formulas(lead):
    assert cell(lead + 'a') == "'" + lead + 'a'
    assert cell('1+1') == '1+1'


def test_safe_file_and_timestamps():
    name = disposition('..// Ànima\r\n/ test"')
    assert '\r' not in name and '\n' not in name and '/' not in name and '%C3%80nima' in name
    assert timestamp(STAMP) == timestamp(STAMP * 1000)
    assert timestamp('2026-09-11T12:15:00+02:00') == '2026-09-11T10:15:00+00:00'
    assert timestamp(None) == ''


def test_creator_all_pages_branch_cells_and_filters(lab):
    start = len(events(lab))
    response = creator(lab, start_date=DAY, end_date=DAY, search_content='discarded')
    rows = unpack(response)
    assert len(rows) == 48 * 3 and len({r['chat_id'] for r in rows}) == 48
    assert 'Ana Student' not in response.text and 'owner' not in response.text and '@example.invalid' not in response.text
    assert 'private instructions' not in response.text and 'data:binary' not in response.text
    assert '-chats-' in response.headers['content-disposition']
    assert {r['chat_title'] for r in rows} == {"'+lab", 'Creator only'}
    assert all(r['chat_created'].endswith('+00:00') for r in rows)
    by_id = {r['message_id']: r for r in rows}
    assert by_id['q']['content'] == "'" + TEXT and by_id['q']['on_current_branch'] == '1'
    assert by_id['earlier']['on_current_branch'] == '0' and by_id['earlier']['model'] == "'@formula"
    assert by_id['latest']['content'] == 'answer' and by_id['latest']['on_current_branch'] == '1'
    assert by_id['latest']['parent_id'] == by_id['earlier']['parent_id'] == 'q'
    logged = events(lab)[start:]
    assert len(logged) == 1
    assert logged[0][:4] == (lab['people']['owner'][0]['id'], None, 'assistant', str(lab['tutor']))
    details = json.loads(logged[0][4])
    assert details['rows'] == 144 and details['status'] == 'complete'
    assert details['filters']['end_date'] == DAY and 'discarded' not in logged[0][4]
    assert {row["user"] for row in rows} == {"Anonymous"}
    filtered = unpack(creator(lab, source="lamb_internal", search_content="discarded"))
    assert len(filtered) == 72 and all(r["chat_title"] == "Creator only" for r in filtered)
    assert unpack(creator(lab, user_id="1")) == []
    assert unpack(creator(lab, search_content='no such conversation')) == []


def test_creator_shared_history_and_unrelated_colleague(lab):
    result = creator(lab, 'second')
    rows = unpack(result)
    assert len(rows) == 146 and 'second course' in result.text and 'Creator only' in result.text
    assert creator(lab, 'colleague').status_code == 403
    assert creator(lab, start_date='invalid').status_code == 400
    assert creator(lab, format='xlsx').status_code == 422


def test_lti_scope_disclosure_identity_and_wrong_tokens(lab):
    db = lab['db']
    a = lab['courses']['first course'][0]
    start = len(events(lab))
    response = dashboard(lab, assistant_id=lab['tutor'])
    rows = unpack(response)
    assert len(rows) == 73 and all(row['user'] == 'Student' for row in rows)
    assert 'Ana Student' not in response.text and 'hidden@invalid' not in response.text
    assert 'Creator only' not in response.text and 'second course' not in response.text
    logged = events(lab)[start:]
    assert len(logged) == 1
    assert logged[0][:4] == (None, 'lms-teacher', 'activity', str(a['id']))
    assert json.loads(logged[0][4])['rows'] == 73
    assert unpack(dashboard(lab, assistant_id=999999)) == []
    before = len(events(lab))
    expired = auth.create_token({'lti_type': 'dashboard', 'lti_resource_link_id': a['resource_link_id'],
                                 'lti_activity_id': a['id'], 'lti_lms_user_id': 't'}, expires_delta=timedelta(days=-1))
    assert dashboard(lab, token=expired).status_code == 403
    assert dashboard(lab, resource_link_id=lab['courses']['second course'][0]['resource_link_id']).status_code == 403
    assert dashboard(lab, token='bad-token').status_code == 403
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {db.table_prefix}lti_activities SET chat_visibility_enabled=0 WHERE id=?", (a['id'],))
    try:
        assert dashboard(lab).status_code == 403
        assert len(events(lab)) == before
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {db.table_prefix}lti_activities SET chat_visibility_enabled=1 WHERE id=?", (a['id'],))


def test_anonymized_creator_and_named_activity_are_independent(lab):
    db = lab['db']
    a = lab['courses']['first course'][0]
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {db.table_prefix}lti_activities SET identify_chat_originator=1 WHERE id=?", (a['id'],))
    try:
        assert {r['user'] for r in unpack(dashboard(lab))} == {'Ana Student'}
        assert 'Ana Student' not in creator(lab).text
        assert db.update_organization_config(a['organization_id'], {'analytics': {'anonymize_users': False}})
        visible = unpack(creator(lab, search_content='discarded'))
        assert {r['user'] for r in visible} == {'Anonymous'}
        view = lab['client'].get(f"/creator/analytics/assistant/{lab['tutor']}/chats",
            headers=lab['people']['owner'][1], params={'per_page': 100, 'search_content': 'discarded'}).json()
        assert {r['id'] for r in view['chats']} == {r['chat_id'] for r in visible}
        assert all(r['user_name'] is None and r['user_id'] is None and r['user_email'] is None for r in view['chats'])
        assert 'Ana Student' not in creator(lab, search_content='second course').text
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {db.table_prefix}lti_activities SET identify_chat_originator=0 WHERE id=?", (a['id'],))
        db.update_organization_config(a['organization_id'], {'features': {}})


def test_failed_audit_refuses_export(lab, monkeypatch):
    monkeypatch.setattr(type(lab['db']), 'write_audit_log', lambda *args, **kwargs: None)
    for result in [creator(lab), dashboard(lab)]:
        assert result.status_code == 503
        assert 'discarded' not in result.text


def test_audit_upgrade_keeps_existing_entries_indexes_and_constraints():
    with closing(sqlite3.connect(':memory:')) as c:
        c.executescript('''PRAGMA foreign_keys=ON;
            CREATE TABLE T_organizations(id INTEGER PRIMARY KEY);
            CREATE TABLE T_Creator_users(id INTEGER PRIMARY KEY);
            INSERT INTO T_organizations VALUES(1);
            INSERT INTO T_Creator_users VALUES(2);''')
        migrations = MigrationRunner(SimpleNamespace(table_prefix='T_'))
        migrations._migration_25(c.cursor())
        c.execute("INSERT INTO T_audit_log VALUES(42,1,2,'library.create','library','x','{}',1)")
        migrations._migration_46(c.cursor())
        migrations._migration_46(c.cursor())
        assert c.execute('SELECT * FROM T_audit_log').fetchone() == (42, 1, 2, 'library.create', 'library', 'x', '{}', 1, None)
        assert c.execute("PRAGMA index_info('idx_T_audit_log_org_date')").fetchall()
        for actor, lti, target in [(None, None, 'activity'), (2, 'x', 'activity'), (None, 'x', 'library'), (999, None, 'library')]:
            with pytest.raises(sqlite3.IntegrityError):
                c.execute("INSERT INTO T_audit_log VALUES(NULL,1,?,'test',?,'x','{}',1,?)", (actor, target, lti))
        assert not c.execute("PRAGMA foreign_key_check").fetchall()


def test_large_stream_is_chunked_and_marks_a_disconnect_in_the_same_event(lab):
    from lamb.services.chat_csv import ChatCSV
    db = lab['db']
    owner = lab['people']['owner'][0]
    query = """WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<400)
               SELECT i AS id, 'Title' AS title, 1 AS created_at, 2 AS updated_at, ? AS chat,
                      5 AS assistant_id, 'Tutor' AS assistant_name, 'Anonymous' AS user_label FROM n"""

    def stream():
        return ChatCSV(db, query, [GRAPH], name='Tutor', organization_id=owner['organization_id'],
                       actor_id=owner['id'], target_type='assistant', target_id=lab['tutor'], filters={})

    before = len(events(lab))
    partial = stream()
    first = next(partial._source)
    assert first.startswith(b'\xef\xbb\xbf') and 0 < partial.count < 1200
    partial._finish()
    complete = stream()
    chunks = list(complete._source)
    complete._finish()
    assert len(chunks) > 1 and complete.count == 1200
    details = [json.loads(e[4]) for e in events(lab)[before:]]
    assert [(e['status'], e['rows']) for e in details] == [('incomplete', partial.count), ('complete', 1200)]
