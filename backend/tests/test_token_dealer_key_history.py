"""The handoff form and the last-used timestamp both refer to one specific key."""
from contextlib import closing
from datetime import datetime, timezone
import re
import sqlite3

import pytest

from lamb.token_dealer import lti, wiring
from lamb.token_dealer.ledger import UsageLedger
from tests.test_token_dealer import log
from tests.test_token_dealer_handoff import _student
from tests.test_token_dealer_lti import env, PREFIX  # noqa: F401


def test_repeated_replacement_form_keeps_the_key_just_delivered(env):
    a, token = _student(env)
    answer = {'token':token, 'accept':lti.NOTICE_VERSION}
    assert 'sk-secret-1' in env.client.post(PREFIX+'/issue', data=answer).text
    page = env.client.get(PREFIX+'/student', params={'token':token})
    form = dict(re.findall('name="([^"]*)" value="([^"]*)"', page.text))
    assert form['rotate'] == '1' and form['current_key'] == '1'
    assert 'sk-secret-2' in env.client.post(PREFIX+'/issue', data=form).text
    key = env.store.get_current_key(a['id'], 'student')
    for replay in (form, {**form, 'current_key':''}, {**form, 'current_key':'bad'}):
        again = env.client.post(PREFIX+'/issue', data=replay)
        assert 'key has changed' in again.text and 'sk-secret-' not in again.text
        assert env.store.get_current_key(a['id'], 'student') == key
    assert env.proxy.n == 2


def test_last_success_ignores_out_of_order_failed_and_repeated_rows(env):
    a, token = _student(env)
    env.client.post(PREFIX+'/issue', data={'token': token, 'accept': lti.NOTICE_VERSION})
    key = env.store.get_current_key(a['id'], 'student')
    ledger = wiring.ledger()
    index = env.store.key_index()
    def read():
        return env.client.get(PREFIX+'/student', params={'token':token}).text
    assert 'No successful request logged' in read()
    when = '2026-10-12T12:31:07+02:00'
    rows = [log('new','hash-1',start=when), log('old','hash-1'),
            log('future','hash-1',start='2026-10-15T00:01:00Z',status='failure')]
    assert ledger.record(rows, index) == (3, 0)
    assert ledger.record(rows[::-1], index) == (0, 3)
    expected = int(datetime.fromisoformat(when).timestamp())
    assert ledger.last_use(1, a['id']) == {key['id']:(expected, False)}
    assert ledger.last_use(1, a['id'], key_id=991) == {}
    assert ledger.last_use(2, a['id']) == ledger.last_use(1, a['id']+1) == {}
    label = '2026-10-12 10:31:07 UTC'
    assert label in read()
    teacher = lti.make_token({'type':'manage','activity_id':a['id'],'lms_user_id':'teacher-1'})
    assert label not in env.client.get(PREFIX+'/manage', params={'token':teacher}).text
    assert label in env.client.post(PREFIX+'/students',data={'token':teacher}).text
    env.client.post(PREFIX+'/issue',data={'token':token,'accept':lti.NOTICE_VERSION,
                                           'rotate':'1','current_key':str(key['id'])})
    assert label not in read() and 'No successful request logged' in read()


def test_upgrade_preserves_older_slots_without_pretending_to_know_the_second(tmp_path):
    path = tmp_path / 'old.sqlite'
    minute = int(datetime(2026, 10, 12, 12, 40, tzinfo=timezone.utc).timestamp())
    with closing(sqlite3.connect(path)) as c, c:
        c.execute('CREATE TABLE usage_slot (key_id, activity_id, organization_id, slot_start, model, '
                  'requests_ok, requests_refused, prompt_tokens, completion_tokens, '
                  'PRIMARY KEY (key_id, slot_start, model))')
        c.execute('INSERT INTO usage_slot VALUES (7, 42, 3, ?, "model", 1, 0, 5, 6)', (minute,))
    for _ in range(2):
        ledger = UsageLedger(path)
        assert ledger.last_use(3, 42) == {7: (minute, True)}
        assert ledger.billed(42) == {7:11}
    ledger.record([log('late', 'hash')], {'hash':(7,42,3)})
    assert ledger.last_use(3, 42) == {7: (minute, True)}
    assert 'Window starting' in lti._last_use_label(ledger.last_use(3, 42)[7])
    ledger.record([log('latest','hash', start=minute+1500)], {'hash':(7,42,3)})
    assert ledger.last_use(3,42)[7] == (minute+1500,False)


def test_failed_batch_does_not_publish_a_last_use(tmp_path):
    ledger = UsageLedger(tmp_path / 'usage.db')
    with pytest.raises(ValueError):
        ledger.record([log('one','key'),log('two','key',p=-1)], {'key':(1,2,3)})
    assert not ledger.last_use(3,2)
