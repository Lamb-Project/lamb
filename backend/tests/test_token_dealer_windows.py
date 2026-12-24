"""Course windows and accounting use the interval last saved by the instructor."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
import sqlite3

import pytest

from lamb.token_dealer import lti, wiring
from lamb.token_dealer.admin import preserve_slot_length
from lamb.token_dealer.wiring import ledger as configured_ledger
from tests.test_token_dealer_lti import configure, env, PREFIX


def tokens(aid):
    return (lti.make_token({'type': 'student', 'activity_id': aid, 'lms_user_id': 'stu-1'}),
            lti.make_token({'type': 'manage', 'activity_id': aid, 'lms_user_id': 'teacher-1'}))


def test_changed_default_only_applies_after_the_teacher_explicitly_accepts_it(env):
    env.settings['s'] = replace(env.settings['s'], slot_minutes=5)
    a = configure(env, pool_tokens='50000', slot_tokens='2000')
    assert a['slot_minutes'] == 5
    student, manager = tokens(a['id'])
    assert 'step="300"' in env.client.post(PREFIX + '/manage', data={'token': manager}).text
    env.client.post(PREFIX + '/issue', data={'token': student, 'accept': lti.NOTICE_VERSION})
    env.settings['s'] = replace(env.settings['s'], slot_minutes=15)
    second = lti.make_token({'type': 'student', 'activity_id': a['id'], 'lms_user_id': 'stu-2'})
    env.client.post(PREFIX + '/issue', data={'token': second, 'accept': lti.NOTICE_VERSION})
    assert [args[7] for name, args, _ in env.proxy.calls if name == 'generate_key'] == ['5m', '5m']
    assert 'this 5-minute slot' in env.client.post(PREFIX + '/student', data={'token': second}).text
    teacher = env.client.post(PREFIX + '/manage', data={'token': manager}).text
    assert 'name="use_interval" value="15"' in teacher
    form = {'token': manager, 'models': 'course-model', 'mode': 'weekly', 'days': ['0'],
            'start': '16:05', 'end': '16:15', 'timezone': 'Europe/Madrid',
            'pool_tokens': '50000', 'slot_tokens': '2000'}
    env.client.post(PREFIX + '/configure', data=form)
    current = env.store.get_activity(a['id'])
    assert current['schedule']['weekly'][0]['start'] == '16:05'
    assert current['slot_minutes'] == 5
    assert not [cmd for cmd, _, _ in env.proxy.calls if cmd == 'update_key']
    form.update(start='16:00', use_interval='30')
    env.client.post(PREFIX + '/configure', data=form)
    assert env.store.get_activity(a['id'])['slot_minutes'] == 5
    env.client.post(PREFIX + '/configure', data=dict(form, use_interval='15'))
    assert env.store.get_activity(a['id'])['slot_minutes'] == 15
    updates = [kwargs['budget_limits'] for cmd, _, kwargs in env.proxy.calls if cmd == 'update_key']
    assert updates == [[{'budget_duration': '15m', 'max_budget': 0.002}]] * 2
    assert 'this 15-minute slot' in env.client.post(PREFIX + '/student', data={'token': student}).text


def test_a_five_minute_schedule_can_open_in_the_second_half_of_a_ten_minute_block(env):
    env.settings['s'] = replace(env.settings['s'], slot_minutes=5, margin_minutes=0)
    a = configure(env, pool_tokens='50000', slot_tokens='2000')
    _, manager = tokens(a['id'])
    env.client.post(PREFIX + '/configure', data={
        'token': manager, 'models': 'course-model', 'mode': 'weekly', 'days': ['0'],
        'start': '16:05', 'end': '16:15', 'timezone': 'Europe/Madrid',
        'pool_tokens': '50000', 'slot_tokens': '2000'
    })
    now = datetime(2026, 10, 12, 14, 4, tzinfo=timezone.utc)
    state = lti._state(env.store.get_activity(a['id']), now)
    assert not state['open'] and state['next_change'].endswith('16:05')


def test_pinning_legacy_rows_shares_the_organization_update_transaction(tmp_path):
    with closing(sqlite3.connect(tmp_path / 'old.db')) as db:
        db.execute("CREATE TABLE X_token_dealer_activities(organization_id INTEGER, schedule_json TEXT)")
        db.executemany("INSERT INTO X_token_dealer_activities VALUES(?, ?)", [
            (3, '{"timezone":"UTC"}'), (3, '{"slot_minutes":15}'), (4, '{}')
        ])
        db.commit()

        def lengths():
            return [r[0] for r in db.execute("SELECT json_extract(schedule_json, '$.slot_minutes') "
                                            "FROM X_token_dealer_activities ORDER BY rowid")]

        expected = {'token_dealer': {'slot_minutes': 5}}
        preserve_slot_length(db, 'X_', 3, expected, {})
        assert lengths() == [5, 15, None]
        db.rollback()
        assert lengths() == [None, 15, None]
        with db:
            preserve_slot_length(db, 'X_', 3, expected, {})
            preserve_slot_length(db, 'X_', 3, {}, expected)
        assert lengths() == [5, 15, None]


@pytest.mark.parametrize('minutes', [1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30, 60])
def test_each_school_sees_only_its_current_slot_and_remaining_balance(env, monkeypatch, tmp_path, minutes):
    monkeypatch.setattr(wiring, 'ledger_path', lambda: tmp_path / 'buckets.db')
    monkeypatch.setattr(wiring, 'ledger', configured_ledger)
    env.settings['s'] = replace(env.settings['s'], slot_minutes=minutes)
    a = configure(env, pool_tokens='50000', total_tokens='5000', slot_tokens='2000')
    student, manager = tokens(a['id'])
    env.client.post(PREFIX + '/issue', data={'token': student, 'accept': lti.NOTICE_VERSION})
    key = env.store.get_current_key(a['id'], 'stu-1')
    start = int(datetime(2026, 10, 12, 13, tzinfo=timezone.utc).timestamp()) + minutes * 60
    monkeypatch.setattr(lti, 'time', SimpleNamespace(time=lambda: start + 40))
    ledger = wiring.ledger()
    ledger.record([{'request_id': rid, 'api_key': key['proxy_token'], 'startTime': at,
                    'prompt_tokens': count} for rid, at, count in [
                        ('previous', start - 1, 347), ('current', start, 111)
                    ]], env.store.key_index())
    result = env.client.post(PREFIX + '/student', data={'token': student}).text
    assert '111 of 2,000' not in result and '458 of 5,000' not in result
    assert '1,889 tokens' in result and '4,542 tokens' not in result and '49,542 tokens' not in result
    teacher = env.client.post(PREFIX + '/manage', data={'token': manager}).text
    assert '>111</td>' in teacher and '>458</td>' in teacher
