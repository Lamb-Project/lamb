"""Deleting private chart snapshots leaves only an owner-scoped terminal reference."""
import asyncio
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

from lamb.moodle.charts import ChartStore
from lamb.moodle.runtime import MoodleRuntime
from tests.test_moodle_charts import snapshot, runtime
from tests.test_admin_keys import place


def test_removal_frees_capacity_and_interrupted_rename_does_not_restore_data(tmp_path):
    store = ChartStore(runtime(tmp_path))
    with patch('lamb.moodle.charts.MAX_CHARTS', 1):
        chart = store.save(snapshot(), {'course_id': 2})
        source = store.root / (chart + '.json')
        with pytest.raises(ValueError, match='storage is full'):
            store.save(snapshot(), {})
        with patch.object(store, '_finalize', side_effect=OSError('interrupted')), pytest.raises(OSError):
            store.delete(chart)
        assert source.read_bytes() == b'{"deleted":true}'
        assert store.is_deleted(chart)
        another = store.save(snapshot(), {})
        assert not source.exists()
        assert [x['chart_id'] for x in store.listing()['items']] == [another]
        assert store.read(chart) == store.delete(chart)
        assert store.delete(chart)['status'] == 'deleted'
        assert (store.root / (chart + '.deleted')).stat().st_mode & 0o777 == 0o600
        assert store.read(another)['rows']


def test_active_and_deleted_snapshots_are_only_visible_to_the_same_owner_and_org(tmp_path):
    store = ChartStore(runtime(tmp_path))
    chart = store.save(snapshot(), {'course_id': 2})
    moved = runtime(tmp_path)
    moved.store.organization_id = 9
    for attempt in range(2):
        for other in (ChartStore(runtime(tmp_path, 3)), ChartStore(moved)):
            for operation in (other.read, other.delete):
                with pytest.raises(PermissionError):
                    operation(chart)
            assert not other.is_deleted(chart)
        assert store.delete(chart)['status'] == 'deleted'
    for bad in (None, '', 'not-a-uuid', '../' + chart, str(uuid4())):
        with pytest.raises(PermissionError):
            store.delete(bad)


def test_same_result_for_a_deleted_reference_in_shell_and_cli_without_recollecting(tmp_path):
    from lamb.aac.liteshell.shell import LiteShell
    rt = MoodleRuntime(SimpleNamespace(organization_id=8, owner_id=4), cache_root=tmp_path)
    rt.available = lambda: {'moodle.chart.read'}
    store = ChartStore(rt)
    chart = store.save(snapshot(), {'course_id': 2})
    result = store.delete(chart)
    assert set(result) == {'chart_id', 'status', 'retryable', 'evidence_kind', 'refreshed'}
    assert result['status'] == 'deleted' and result['retryable'] is False
    assert rt.execute('chart.read', {'chart_id': chart}) == result
    rt.result_binding = lambda: {'generation': 1}
    shell = LiteShell('', '', 'fixture', 8, user_id=4, moodle=rt, allowed_commands=rt.available())
    answer = asyncio.run(shell.execute('moodle chart read ' + chart))
    assert answer.success and answer.data['status'] == 'deleted', answer
    assert 'course_id' not in answer.result_binding


def test_real_creator_routes_return_the_same_missing_response_and_do_not_call_moodle(place, tmp_path):
    creator, owner = place['people']['member']
    org = place['orgs']['home']
    rt = MoodleRuntime(SimpleNamespace(organization_id=org, owner_id=creator['id']), cache_root=tmp_path)
    store = ChartStore(rt)
    chart = store.save(snapshot(), {'course_id': 2})
    route = '/creator/moodle/charts/' + chart
    client = place['client']
    with patch('lamb.moodle.charts.private_root', return_value=tmp_path), \
         patch('lamb.moodle.runtime.MoodleHTTPClient') as remote:
        def read(headers):
            return client.post('/creator/moodle/tasks', json={'command':'moodle chart read ' + chart}, headers=headers)
        absent = client.get('/creator/moodle/charts/' + str(uuid4()), headers=owner)
        assert absent.status_code == 404
        assert client.delete(route).status_code in (401, 403)
        from lamb.auth_context import _build_auth_context
        from lamb.services import takeover
        token = place['people']['orgadmin'][1]['Authorization'].split()[1]
        support = takeover.start(_build_auth_context(token), creator['id'])
        context = _build_auth_context(support['token'])
        assert context.user['id'] == creator['id']
        denied = client.delete(route, headers={'Authorization': 'Bearer ' + support['token']})
        assert (denied.status_code, denied.json()) == (404, absent.json())
        assert not store.is_deleted(chart)
        assert takeover.end(context.token_payload['takeover'])
        for _ in range(2):
            for user in ['stranger', 'orgadmin', 'system']:
                headers = place['people'][user][1]
                for r in (client.get(route, headers=headers), client.delete(route, headers=headers), read(headers)):
                    assert (r.status_code, r.json()) == (404, absent.json()), r.text
            deletion = client.delete(route, headers=owner)
            assert deletion.status_code == 200 and 'no-store' in deletion.headers['cache-control'], deletion.text
            assert client.get(route, headers=owner).json() == read(owner).json() == deletion.json()
            assert client.get(route + '/image.svg', headers=owner).status_code == 404
        remote.assert_not_called()


def test_deletion_during_render_or_live_acl_check_withholds_the_old_data(tmp_path):
    from fastapi import HTTPException
    from lamb.moodle.router import chart_image
    rt = runtime(tmp_path)
    store = ChartStore(rt)
    chart = store.save(snapshot(), {'course_id': 2})
    rt.validate_result_binding = lambda *args: store.delete(chart)
    assert store.read(chart)['status'] == 'deleted'
    rt.validate_result_binding = lambda *args: None
    other = store.save(snapshot(), {'course_id': 2})
    def render(_):
        store.delete(other)
        return '<svg>private</svg>'
    with patch('lamb.moodle.runtime.MoodleRuntime', return_value=rt), \
         patch('lamb.moodle.charts.render_svg', side_effect=render), pytest.raises(HTTPException) as exc:
        chart_image(other, rt.store)
    assert exc.value.status_code == 404


def test_saved_conversation_reopens_with_deleted_card_and_history_preserved(tmp_path):
    from lamb.aac.router import get_session
    from lamb.auth_context import AuthContext
    from lamb.moodle.runtime import MoodleRuntime
    store = ChartStore(runtime(tmp_path))
    chart = store.save(snapshot(), {'course_id': 2})
    store.delete(chart)
    auth = AuthContext(user={'email': 'fixture@example.invalid', 'id': 1}, token_payload={}, organization={'id': 1})
    history = [{'role': 'user', 'content': 'Question'}, {'role': 'assistant', 'content': 'Earlier reply'}]
    session = {'tool_audit':[{'success':True, 'artifacts':[{'type':'chart','id':chart,'title':'old title'}]}],
               'conversation': history, 'skill_info': {'selected_chart_id': chart}}
    with patch('lamb.aac.router.AACSessionManager') as mgr, \
         patch('lamb.moodle.charts.private_root', return_value=tmp_path):
        mgr.return_value.get_session.return_value = session
        view = asyncio.run(get_session('session', auth))
    assert view['conversation'] == history
    assert view['charts'] == [{'type':'chart','id':chart,'deleted':True}]
    assert session['tool_audit'][0]['artifacts'][0]['title'] == 'old title'
