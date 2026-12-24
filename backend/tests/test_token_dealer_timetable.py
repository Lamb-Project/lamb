"""What the student sees as the next opening agrees with the timetable worker."""
from datetime import datetime, timedelta, timezone

import pytest

from lamb.token_dealer import lti
from lamb.token_dealer import schedule as sched
from tests.test_token_dealer_lti import management_return, configure, env, PREFIX


def instant(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def weekly(zone, days, start, end, **bounds):
    return sched.validate({'timezone': zone, 'mode': 'weekly', **bounds,
                           'weekly': [{'days': days, 'start': start, 'end': end}]}, 5)


@pytest.mark.parametrize('zone,local_start,local_end,now,expected', [
    ('Asia/Kathmandu', '14:00', '14:10', '2026-01-01T08:00', '2026-01-01T08:15'),
    ('Asia/Kathmandu', '14:00', '14:10', '2026-01-01T08:16', '2026-01-01T08:25'),
    ('Europe/Madrid', '02:30', '03:30', '2026-03-29T00:40', '2026-03-29T01:00'),
    ('Europe/Madrid', '02:10', '02:35', '2026-03-29T00:40', '2026-03-30T00:10'),
    ('Europe/Madrid', '02:30', '03:00', '2026-10-25T00:35', '2026-10-25T01:00'),
    ('Europe/Madrid', '02:30', '03:00', '2026-10-25T01:05', '2026-10-25T01:30'),
    ('Australia/Lord_Howe', '02:10', '02:50', '2026-10-03T15:15', '2026-10-03T15:30'),
])
def test_local_offset_missing_time_or_repeated_clock_hour(zone, local_start, local_end, now, expected):
    s = weekly(zone, list(range(7)), local_start, local_end)
    timestamp = instant(now)
    actual = sched.next_change(s, now=timestamp)
    assert actual == instant(expected)
    # Independent sweep at the worker's one-minute timetable resolution.
    before = sched.is_open(s, now=timestamp)
    t = timestamp
    while t < actual:
        assert sched.is_open(s, now=t) == before
        t += timedelta(minutes=1)
    assert sched.is_open(s, now=t) != before


def test_future_start_and_inclusive_local_end_are_not_lost_after_two_weeks():
    now = instant('2026-01-01T08:00')
    term = sched.validate({'timezone': 'America/New_York', 'from': '2026-09-01', 'until': '2026-12-21'})
    assert sched.next_change(term, now=now) == instant('2026-09-01T04:00')
    assert sched.next_change(term, now=now, horizon_days=14) is None
    assert sched.next_change(term, now=instant('2026-09-15T00:00')) == instant('2026-12-22T05:00')
    assert sched.next_change(term, now=instant('2027-01-10T00:00')) is None
    s = weekly('Europe/Madrid', [0], '18:05', '19:50', **{'from':'2026-09-01'})
    assert sched.next_change(s, now=now) == instant('2026-09-07T16:05')
    assert sched.next_change(s, 'open', now) is None
    assert sched.next_change(s, 'closed', now) is None
    s['until'] = '2026-09-04'
    assert sched.next_change(s, now=now) is None


def test_overlapping_windows_do_not_announce_a_false_close():
    s = weekly('UTC', [1], '10:00', '11:00')
    s['weekly'].append({'days':[1], 'start':'10:50', 'end':'12:00'})
    assert sched.next_change(s, now=instant('2026-09-01T10:20')) == instant('2026-09-01T12:00')


@pytest.mark.parametrize('minutes,start,end', [
    (15, '09:45', '11:15'), (5, '09:55', '11:05'), (0, '10:00', '11:00'),
])
def test_student_access_edges(minutes, start, end):
    s = weekly('UTC', [0], '10:00', '11:00', margin_minutes=minutes)
    first, last = (instant('2026-10-12T' + hm) for hm in (start, end))
    assert sched.next_change(s, now=first - timedelta(seconds=1)) == first
    assert sched.is_open(s, now=first)
    assert not sched.is_open(s, 'closed', first)
    assert sched.next_change(s, now=first) == last
    assert not sched.is_open(s, now=last)


def test_student_margin_crosses_midnight_at_both_ends_of_term():
    bounds = {'from': '2026-10-12', 'until': '2026-10-12'}
    s = weekly('UTC', [0], '00:05', '23:55', margin_minutes=15, **bounds)
    early, late = instant('2026-10-11T23:50'), instant('2026-10-13T00:10')
    assert sched.next_change(s, now=early - timedelta(seconds=1)) == early
    assert sched.is_open(s, now=early)
    assert sched.next_change(s, now=early) == late
    assert sched.is_open(s, now=late - timedelta(seconds=1))
    assert not sched.is_open(s, now=late)
    assert not sched.is_open(s, 'closed', early)
    assert sched.expiry({'override': 'auto', 'schedule': s}) >= late.timestamp()
    assert not sched.is_open(s, now=early + timedelta(days=7))


def test_overlapping_margins_do_not_announce_a_false_closure():
    s = weekly('UTC', [0], '09:00', '10:00', margin_minutes=15)
    s['weekly'].append({'days': [0], 'start': '10:30', 'end': '11:00'})
    assert sched.next_change(s, now=instant('2026-10-12T08:45')) == instant('2026-10-12T11:15')


def test_madrid_clock_change_only_pads_actual_teaching_time():
    s = weekly('Europe/Madrid', [6], '02:30', '03:30', margin_minutes=15)
    assert sched.next_change(s, now=instant('2026-03-29T00:30')) == instant('2026-03-29T00:45')
    s = weekly('Europe/Madrid', [6], '02:10', '02:30', margin_minutes=5)
    assert sched.next_change(s, now=instant('2026-10-25T00:35')) == instant('2026-10-25T01:05')


def test_teacher_can_add_edit_and_remove_windows_without_truncating_the_schedule(env):
    a = configure(env, pool_tokens='50000', slot_tokens='2000')
    t = lti.make_token({'type': 'manage', 'activity_id': a['id'], 'lms_user_id': 'teacher-1'})
    first = {'token': t, 'models': 'course-model', 'mode': 'weekly', 'days': ['0', '2'],
             'start':'09:00', 'end':'11:00', 'timezone':'Europe/Madrid',
             'pool_tokens':'50000', 'slot_tokens':'2000'}
    other = {'days_1':['3'], 'start_1':'16:00', 'end_1':'17:00'}
    path = PREFIX + '/configure'

    def windows():
        return env.store.get_activity(a['id'])['schedule']['weekly']

    page = management_return(env.client, '/configure', {**first, **other})
    assert page.status_code == 200 and 'name="start_1"' in page.text and 'name="remove_1"' in page.text
    assert env.store.get_activity(a['id'])['schedule']['margin_minutes'] == 15
    assert len(windows()) == 2 and windows()[1]['days'] == [3]
    env.client.post(path, data={**first, 'end':'11:10'})  # older editor
    assert len(windows()) == 2 and windows()[0]['end'] == '11:10'
    env.client.post(path, data={**first, **other, 'days_1':['3','4'], 'end_1':'17:30'})
    assert windows()[1] == {'days':[3,4], 'start':'16:00', 'end':'17:30'}
    before = windows()
    for failure in [{'days':['bad']}, {'days_1':[]}, {'end_1':''}, {'start_1':'16:13'}]:
        page = management_return(env.client, '/configure', {**first, **other, **failure})
        assert page.status_code == 200 and 'role="alert"' in page.text
        assert windows() == before
    env.client.post(path, data={**first, **other, 'remove_1':'1'})
    assert windows() == [{'days':[0,2], 'start':'09:00', 'end':'11:00'}]


def test_generated_timetables_agree_with_the_minute_worker():
    from random import Random

    def hm(value):
        return '%02d:%02d' % divmod(value, 60)

    rng = Random(540)
    zones = ['America/Santiago', 'Europe/Madrid', 'America/New_York', 'Asia/Kathmandu',
             'Australia/Lord_Howe', 'Asia/Kolkata', 'Pacific/Chatham', 'UTC']
    for _ in range(150):
        now = instant('2026-01-01') + timedelta(days=rng.randrange(365), minutes=rng.randrange(1440))
        zone = rng.choice(zones)
        slots = rng.choice([1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30, 60])
        windows = []
        for _ in range(1 + rng.randrange(3)):
            start, end = sorted(rng.sample(range(0, 1440, slots), 2))
            windows.append(dict(days=rng.sample(range(7), 1 + rng.randrange(7)), start=hm(start), end=hm(end)))
        spec = sched.validate(dict(timezone=zone, mode='weekly', weekly=windows), slots)
        predicted = sched.next_change(spec, now=now, slot_minutes=slots)
        current = sched.is_open(spec, now=now)
        for minute in range(1, 14 * 1440 + 1):
            t = now + timedelta(minutes=minute)
            if current != sched.is_open(spec, now=t):
                assert t == predicted, (spec, now, t, predicted)
                break
        else:
            assert predicted is None
