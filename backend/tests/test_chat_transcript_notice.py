"""lamb-0.8: a chat activity whose teachers can read transcripts tells each student once, before
the chat opens; entering the chat is the acceptance and is recorded (Marc, 2026-10-16)."""
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.testclient import TestClient

import lamb.modules.chat as chat_pkg
from lamb.modules.chat import ChatModule, notice

ACTIVITY = {'id': 9, 'resource_link_id': 'rl-9', 'activity_name': 'Python tutor', 'owi_group_id': 'g',
            'chat_visibility_enabled': 1}
CTX = SimpleNamespace(resource_link_id='rl-9', username='charlie', display_name='Charlie Brown',
                      lms_user_id='lms-42', lms_instance='', context_title='Introduction to Python')


@pytest.fixture
def mod(monkeypatch):
    from lamb.modules.chat import student
    from contextlib import contextmanager
    import sqlite3
    conn=sqlite3.connect(":memory:",check_same_thread=False)
    conn.row_factory=sqlite3.Row
    conn.execute("""CREATE TABLE lti_activity_users(id INTEGER PRIMARY KEY,activity_id,user_email,user_name,
        user_display_name,lms_user_id,is_instructor,last_access_at,access_count,created_at,consent_given_at)""")
    @contextmanager
    def database():
        with conn:
            yield conn,""
    monkeypatch.setattr(student,"database",database)
    activity=dict(ACTIVITY,status="active")
    m=ChatModule.__new__(ChatModule)
    m.db_manager=SimpleNamespace(get_lti_activity_by_resource_link=lambda key:activity if key=="rl-9" else None)
    monkeypatch.setattr(chat_pkg,"ChatModule",lambda:m)
    app=FastAPI()
    app.include_router(notice.router,prefix="/lamb/v1/modules/chat")
    try:
        yield SimpleNamespace(m=m,db=conn,activity=activity,client=TestClient(app,follow_redirects=False))
    finally:
        conn.close()


def _token(page):
    return re.search(r'name="token" value="([^"]+)"', page.body.decode()).group(1)


def test_first_launch_shows_the_notice_and_does_not_enter(mod):
    page = mod.m.on_student_launch(CTX)
    assert isinstance(page, HTMLResponse)
    body = page.body.decode()
    assert 'Your teacher can read your conversations' in body and 'By entering the chat you accept' in body
    assert 'activity dashboard' in body and 'teachers who share the assistant' in body
    assert 'hide your account name and ID' in body and 'Anything you type can still identify you' in body
    assert 'action="' in body and '/lamb/v1/modules/chat/enter' in body
    assert mod.db.execute('SELECT COUNT(*) FROM lti_activity_users').fetchone()[0]==0


def test_entering_records_acceptance_and_opens_the_chat(mod):
    token = _token(mod.m.on_student_launch(CTX))
    r = mod.client.post('/lamb/v1/modules/chat/enter', data={'token': token})
    assert r.status_code == 303 and r.headers['location'].endswith('/m/chat/student?activity=9')
    assert mod.db.execute('SELECT COUNT(*) FROM lti_activity_users').fetchone()[0] == 1
    assert mod.db.execute("SELECT consent_given_at FROM lti_activity_users WHERE activity_id=9 AND lms_user_id='lms-42'").fetchone()[0]
    again = mod.m.on_student_launch(CTX)
    assert isinstance(again, RedirectResponse)


def test_no_notice_without_transcript_review(mod):
    mod.activity['chat_visibility_enabled'] = 0
    assert isinstance(mod.m.on_student_launch(CTX), RedirectResponse)


def test_enter_refuses_a_bad_or_foreign_token(mod):
    assert mod.client.post('/lamb/v1/modules/chat/enter', data={'token': 'nonsense'}).status_code == 403
    other = notice.make_token({'id': 9, 'resource_link_id': 'rl-other'}, CTX)
    assert mod.client.post('/lamb/v1/modules/chat/enter', data={'token': other}).status_code == 404
    assert mod.db.execute('SELECT COUNT(*) FROM lti_activity_users').fetchone()[0]==0
