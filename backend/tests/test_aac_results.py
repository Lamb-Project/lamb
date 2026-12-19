"""Bounded model views, faithful readback and owner/connection authority."""
import json
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch

import pytest
from lamb.aac import result_store as rs
from lamb.aac.liteshell.shell import LiteShell, ShellResult
from tests.test_aac_legacy import agent, message, tool, turn


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def store(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setenv('LAMB_DB_PATH', str(root))
    return rs.ResultStore(1, 1)


def saved(store, payload):
    meta = store.save(payload, origin={'command':'assistant.get', 'authority': {
        'version': 1, 'resources': [{'kind': 'assistant', 'id': 42}]}})
    return store.read(meta['result_id'])


def test_compaction_preserves_full_payload_and_controls(store):
    payload={'success':False,'error':'Provider refused request','code':'bad_request',
             'awaiting_user_confirmation':True,'action_executed':False,
             'data':{'id':42,'total':150,'body':'x'*100_000}}
    compact=rs.compact(payload,store=store,origin={'command':'assistant.get'})
    assert len(rs.encode(compact))<=rs.RESULT_BYTES
    for key in ('success','error','code','awaiting_user_confirmation','action_executed'):
        assert compact[key]==payload[key]
    assert compact['data']['id']==42 and compact['data']['total']==150
    assert store.read(compact['context_result']['result_id'])['payload']==payload
    assert rs.compact({'success':True},store=store,origin={})=={'success':True}


def test_cache_failure_does_not_repeat_or_hide_executed_write():
    payload={'success':True,'action_executed':True,'data':'x'*50_000}
    result=rs.compact(payload,store=None,origin={})
    assert result['success'] and result['action_executed']
    assert not result['context_result']['stored']
    assert 'repeat a write' in result['context_result']['notice']
    assert len(rs.encode(result))<=rs.RESULT_BYTES


def test_owner_org_expiry_integrity_and_paths(store, monkeypatch):
    envelope=saved(store, {'data':'private'})
    identity=envelope['id']
    for forbidden in (rs.ResultStore(1,2),rs.ResultStore(2,1)):
        with pytest.raises(PermissionError): forbidden.read(identity)
    for invalid in ('../secret','not-a-uuid'):
        with pytest.raises(PermissionError): store.read(invalid)
    path=store.folder/(identity+'.json')
    assert path.stat().st_mode & 0o777 == 0o600
    assert store.folder.stat().st_mode & 0o777 == 0o700
    with patch.object(rs.time,'time',return_value=envelope['expires_at']+1):
        with pytest.raises(PermissionError): store.read(identity)
    envelope['payload']['data']='tampered'
    path.write_text(json.dumps(envelope))
    with pytest.raises(PermissionError): store.read(identity)


def test_static_and_symlink_storage_denied(store, tmp_path):
    with pytest.raises(ValueError): rs.ResultStore(1,1,root=Path(rs.__file__).resolve().parents[2]/'static'/'results')
    link=tmp_path/'link';link.symlink_to(store.folder.parent)
    with pytest.raises(ValueError): rs.ResultStore(1,1,root=link)
    envelope=saved(store,{'data':'private'})
    path=store.folder/(envelope['id']+'.json')
    path.unlink();path.symlink_to(tmp_path/'secret')
    with pytest.raises(PermissionError): store.read(envelope['id'])


def test_quota_and_file_limit(store,monkeypatch):
    monkeypatch.setattr(rs,'MAX_RESULTS',2)
    first=saved(store,{'data':1})
    saved(store,{'data':2});third=saved(store,{'data':3})
    with pytest.raises(PermissionError): store.read(first['id'])
    assert len(list(store.folder.glob('*.json')))==2
    assert store.read(third['id'])==third
    monkeypatch.setattr(rs,'MAX_FILE_BYTES',300)
    with pytest.raises(ValueError): store.save({'data':'x'*1000},origin={})
    monkeypatch.setattr(rs,'MAX_FILE_BYTES',2000)
    monkeypatch.setattr(rs,'MAX_OWNER_BYTES',1400)
    saved(store,{'data':'x'*750})
    assert sum(p.stat().st_size for p in store.folder.glob('*.json'))<=1400


def test_saves_in_the_same_clock_tick_evict_the_oldest(store,monkeypatch):
    # test_quota_and_file_limit failed by chance: on a coarse clock its three saves shared one mtime
    # and the eviction could remove a newer result. Here every write lands on the same tick.
    import os,time
    tick=time.time_ns()
    write=rs.atomic_json
    def coarse(path,value):
        write(path,value)
        os.utime(path,ns=(tick,tick))
    monkeypatch.setattr(rs,'atomic_json',coarse)
    monkeypatch.setattr(rs,'MAX_RESULTS',2)
    for _ in range(5):
        for path in store.folder.glob('*.json'): path.unlink()
        first,second,third=(saved(store,{'data':n}) for n in range(3))
        with pytest.raises(PermissionError): store.read(first['id'])
        assert store.read(second['id'])==second and store.read(third['id'])==third


def test_unicode_string_readback_is_exact_and_each_page_bounded(store):
    original=('é🔎\\\"\n'*8000)+'END OF EVIDENCE'
    envelope=saved(store,{'data':{'odd/key~':original}})
    offset=0;text='';pages=0
    while True:
        page=rs.page(envelope,'/data/odd~1key~0',offset)
        assert len(rs.encode({'success':True,'data':page}))<=rs.RESULT_BYTES-512
        assert rs.compact({'success':True,'data':page},store=store,origin={})=={'success':True,'data':page}
        text+=page['text'];pages+=1
        if page['next_command'] is None:break
        offset=page['next_offset']
    assert text==original and pages>10
    for path in ('/data/odd~2key','data','/absent','/data/~'):
        with pytest.raises(ValueError):rs.page(envelope,path)
    for offset in (-1,True,10**7):
        with pytest.raises(ValueError):rs.page(envelope,'/data/odd~1key~0',offset)


def test_collection_pages_keep_indexes_counts_and_truthful_previews(store):
    rows=[{'id':i,'body':'y'*5000} for i in range(53)]
    envelope=saved(store,{'data':rows})
    seen=[];offset=0
    while True:
        page=rs.page(envelope,'/data',offset)
        assert page['total_items']==53
        assert len(rs.encode(page))<rs.RESULT_BYTES
        for item in page['items']:
            assert item['complete'] is False and item['read_command']
            seen.append(item['key'])
        if page['next_offset'] is None:break
        offset=page['next_offset']
    assert seen==list(range(53))
    assert rs.page(envelope,'/data/52/id')['value']==52
    assert rs.page(envelope,'/data',53)['items']==[]
    with pytest.raises(ValueError):rs.page(envelope,'/data/01')


@pytest.mark.anyio
@pytest.mark.parametrize('streaming',[False,True])
async def test_provider_bounded_transcript_full_and_reopen_prefix(store,streaming):
    a,provider,fake=agent([message(tools=[tool('lamb assistant get 42')]),message('done')])
    shell=LiteShell(server_url="",token="fixture",user_email="fixture@example.invalid",user_id=1,organization_id=1)
    fake.model_result=shell.model_result
    fake.execute.return_value=ShellResult(True,data={'id':42,'system_prompt':'x'*100_000})
    await turn(a,streaming)
    raw=next(m for m in a.conversation if m['role']=='tool')
    assert len(raw['content'])>100_000
    sent=next(m for m in provider.calls[-1]['messages'] if m['role']=='tool')
    assert len(sent['content'].encode())<=rs.RESULT_BYTES
    assert '_aac_model_content' not in sent
    assert sent['tool_call_id']==raw['tool_call_id']
    b,other,other_fake=agent([message('still done')])
    other_fake.model_result=shell.model_result
    b.conversation=json.loads(json.dumps(a.conversation))
    await turn(b,streaming)
    assert other.calls[0]['messages'][:len(provider.calls[-1]['messages'])]==provider.calls[-1]['messages']


@pytest.mark.anyio
async def test_confirmation_retains_exact_command_executes_once_and_bounds_reply(store):
    a,provider,fake=agent([message(tools=[tool('lamb assistant update 42 --description "reviewed text"')]),message('Approve?'),message('Saved')])
    shell=LiteShell(server_url="",token="fixture",user_email="fixture@example.invalid",user_id=1,organization_id=1);fake.model_result=shell.model_result
    fake.execute.return_value=ShellResult(True,data={'id':42,'system_prompt':'x'*100_000})
    await a.chat('Update it')
    assert a.pending_action['command']=='lamb assistant update 42 --description "reviewed text"'
    fake.execute.assert_not_awaited()
    await a.chat('yes')
    fake.execute.assert_awaited_once()
    assert not a.pending_action
    full=next(m for m in a.conversation if m.get('content','').startswith('[System: User approved.'))
    assert len(full['content'])>100_000
    sent=next(m for m in provider.calls[-1]['messages'] if m.get('content','').startswith('[System: User approved.'))
    assert len(sent['content'])<rs.RESULT_BYTES+100


def test_workflow_instructions_complete_or_rejected_before_activation(store):
    a,_,_=agent([]);a.skill_state={'context':{}}
    prompt=a.activate_skill('manage-learning-scenarios')
    result={'success':True,'skill_loaded':'manage-learning-scenarios','data':prompt}
    assert len(rs.encode(result))>rs.RESULT_BYTES
    assert rs.compact(result,store=store,origin={},trusted_workflow=True)==result
    a.skill_state={'context':{}}
    with patch('lamb.aac.skill_routing.load_skill',return_value={'metadata':{'id':'huge'},'prompt':'x'*40_000}):
        with pytest.raises(ValueError,match='not activated'):a.activate_skill('huge')
    assert 'active_snapshot' not in a.skill_state
    assert a.required_skill('result.read',['id'],{}) is None


def test_read_result_enforces_current_owner_and_role(store):
    from lamb.aac.result_reader import read_result
    identity=saved(store,{'data':'owned'})['id']
    auth=N(user={'id':1},organization={'id':1,'config':{}},is_system_admin=False,is_org_admin=False,
           can_access_assistant=lambda _: 'owner')
    with patch('lamb.aac.brief.role_axes',return_value={'layers':['creator']}):
        assert read_result(auth,identity,'/data')['text']=='owned'
        auth.user['id']=2
        with pytest.raises(PermissionError):read_result(auth,identity)
        auth.user['id']=1
        with patch('lamb.aac.authorization.allowed_commands',return_value=set()):
            with pytest.raises(PermissionError):read_result(auth,identity)


def test_moodle_readback_checks_revocation_course_and_post_read_change():
    from lamb.moodle.runtime import MoodleRuntime
    runtime=MoodleRuntime(N(organization_id=1,owner_id=1),cipher=N(decrypt=lambda *a,**k:'fixture'))
    binding={'generation':1};runtime.result_binding=lambda:binding
    runtime.available=lambda:{'moodle.forum.posts'}
    runtime.snapshot=lambda:{'record':{'base_url':'http://fixture','moodle_user_id':7,'token_encrypted':'fixture'}}
    with pytest.raises(PermissionError):runtime.validate_result_binding({'generation':2},'moodle.forum.posts')
    with patch('lamb.moodle.runtime.MoodleHTTPClient'),patch('lamb.moodle.runtime.MoodleScope') as scope:
        scope.return_value.require_teacher.side_effect=PermissionError('Revoked teacher role')
        with pytest.raises(PermissionError):runtime.validate_result_binding({**binding,'course_id':42},'moodle.forum.posts')
        scope.return_value.require_teacher.assert_called_once_with(42)
        scope.return_value.require_teacher.side_effect=lambda _:binding.update(generation=2)
        with pytest.raises(PermissionError):runtime.validate_result_binding({'generation':1,'course_id':42},'moodle.forum.posts')


@pytest.mark.anyio
async def test_oversized_pending_command_stays_exact_and_unexecuted(store):
    command='lamb assistant update 42 --description "'+'reviewed '*4000+'"'
    a,provider,fake=agent([message(tools=[tool(command)]),message('Approve?')])
    fake.model_result=LiteShell('', 'fixture', 'fixture@example.invalid', 1, user_id=1).model_result
    await a.chat('Propose the update')
    assert a.pending_action['command']==command
    fake.execute.assert_not_awaited()
    sent=json.loads(next(m for m in rs.provider_messages(a.conversation) if m['role']=='tool')['content'])
    assert sent['awaiting_user_confirmation'] and sent['action']=='assistant.update'
    assert 'approval' in sent['message'] and not sent['command_preview_complete']
    assert len(rs.encode(sent))<=rs.RESULT_BYTES
    assert store.read(sent['context_result']['result_id'])['payload']['command']==command


@pytest.mark.anyio
async def test_liteshell_readback_uses_authenticated_api_and_moodle_bindings(store):
    identity=saved(store,{'data':'private'})['id']
    shell=LiteShell('', 'fixture', 'fixture@example.invalid', 1, user_id=1)
    shell._http_client=N(get=AsyncMock(return_value={'text':'private'}))
    result=await shell.execute(f'lamb result read {identity} --path /data --offset 0')
    assert result.success
    shell._http_client.get.assert_awaited_once_with(f'/creator/aac/results/{identity}',params={'path':'/data','offset':0})
    runtime=N(result_binding=lambda:{'generation':1},context={'course_id':42},execute=lambda *a,**kw:{'body':'x'*20000})
    shell.moodle=runtime
    # Self catalogues must not accidentally bind an unrelated selected course.
    for key,expected in [('course.list',False),('forum.posts',True)]:
        with patch('lamb.aac.liteshell.shell.prepare_command',return_value=('moodle.'+key,[],{},False)):
            raw=await shell.execute('lamb moodle '+key)
            assert raw.success,raw.error
            assert ('course_id' in raw.result_binding)==expected
            projected=shell.model_result('lamb moodle '+key,raw.to_dict())
            envelope=store.read(projected['context_result']['result_id'])
            assert envelope['origin']['moodle']==raw.result_binding


@pytest.mark.anyio
async def test_result_endpoint_owner_denial_and_bad_pointer(store):
    from fastapi import HTTPException
    from lamb.aac.router import read_tool_result
    identity=saved(store,{'data':'private'})['id']
    auth=N(user={'id':1},organization={'id':1,'config':{}},is_system_admin=False,is_org_admin=False,
           can_access_assistant=lambda _: 'owner')
    with patch('lamb.aac.brief.role_axes',return_value={'layers':['creator']}):
        assert (await read_tool_result(identity,path='/data',offset=0,auth=auth))['text']=='private'
        with pytest.raises(HTTPException) as bad:
            await read_tool_result(identity,path='/absent',offset=0,auth=auth)
        assert bad.value.status_code==400
        auth.user['id']=2
        with pytest.raises(HTTPException) as denied:
            await read_tool_result(identity,path='/data',offset=0,auth=auth)
        assert denied.value.status_code==404


@pytest.fixture
def analytics_pages(store, tmp_path, monkeypatch):
    """The same assistant has two independent courses and one private Creator chat."""
    import sqlite3
    from contextlib import closing
    from creator_interface import analytics_router as routes
    from lamb.aac.result_authority import authority
    from lamb.aac.result_reader import read_result
    from lamb.services.activity_analysis import AnalysisStore
    from lamb.services.chat_analytics_service import ChatAnalyticsService
    from tests.native_chat_analytics_fixture import create_reports, create_reviewer

    db = N(table_prefix='QA_', get_connection=lambda: sqlite3.connect(tmp_path / 'sources.db'))
    auth = N(user={'id': 1, 'email': 'teacher'}, organization={'id': 1, 'config': {}},
             is_system_admin=False, is_org_admin=False, can_access_assistant=lambda _: 'owner')
    service = ChatAnalyticsService.__new__(ChatAnalyticsService)
    service.lamb_db = db
    monkeypatch.setattr(routes, 'analytics_service', service)
    monkeypatch.setattr('lamb.services.activity_analysis.LambDatabaseManager', lambda: db)
    monkeypatch.setattr('lamb.aac.brief.role_axes', lambda _: {'layers': ['creator']})
    with closing(db.get_connection()) as c, c:
        create_reports(c, 'QA_')
        create_reviewer(c, 'QA_')
        c.execute('UPDATE QA_lti_activities SET organization_id=1')
        c.execute("INSERT INTO QA_lti_activities VALUES (2,1,'active',1,'teacher')")
        c.executemany("INSERT INTO QA_activity_chat_reports (id,assistant_id,activity_id,display_name) VALUES (?,42,?,?)",
                      [('first', 1, 'Learner'), ('second', 2, None)])
        c.execute('CREATE TABLE QA_lamb_chats (id TEXT, assistant_id INTEGER)')
        c.execute("INSERT INTO QA_lamb_chats VALUES ('internal',42)")
    AnalysisStore(db)

    def update(sql):
        with closing(db.get_connection()) as c, c:
            c.execute(sql)

    def save(command, data):
        payload = {'success': True, 'data': data}
        args = ['42']
        if command in ('analytics.report', 'analytics.chat-detail') and isinstance(data, dict):
            args.append(data.get('id', 'missing'))
        proof = authority(command, args, payload)
        assert proof == {'version': 1, 'resources': [{'kind': 'analysis', 'id': 42}]}
        identity = store.save(payload, origin={'command': command, 'authority': proof})['result_id']
        return lambda path='/data': read_result(auth, identity, path, 0)

    def report(chat):
        key = 'report-' + chat
        data = {'id': key, 'assistant_id': 42, 'content': 'class notes' * 1000,
                'evidence': [{'source': 'activity', 'chat_id': chat}]}
        with closing(db.get_connection()) as c, c:
            c.execute("INSERT INTO QA_activity_analysis VALUES (?,42,1,1,1,1,?)", (key, json.dumps(data)))
        return data

    a, b = report('first'), report('second')
    listing = [{'id': 'first', 'source': 'activity'}, {'id': 'second', 'source': 'activity'},
               {'id': 'internal', 'source': 'lamb_internal'}]
    evidence = a['evidence'] + b['evidence']
    pages = {
        'analytics.analysis-context': {'assistant_id': 42, 'evidence': evidence, 'conversations': [
            {**ref, 'messages': [{'content': 'lesson' * 2000}]} for ref in evidence]},
        'analytics.chats': {'chats': listing},
        'analytics.chat-detail': {'id': 'second', 'user': {'id': None}, 'messages': []},
        'analytics.report': b,
        'analytics.reports': [{'id': a['id']}, {'id': b['id']}],
    }
    return auth, save, update, pages


@pytest.mark.parametrize('command', ['analytics.analysis-context', 'analytics.reports', 'analytics.report',
                                     'analytics.chat-detail', 'analytics.chats'])
def test_analysis_pages_recheck_full_access_and_reject_aggregate_roles(analytics_pages, command):
    auth, save, update, pages = analytics_pages
    read = save(command, pages[command])
    assert read()
    for access in ('shared', 'org_admin', 'none'):
        with patch.object(auth, 'can_access_assistant', return_value=access), patch('lamb.teacher_access.teaches', return_value=False):
            with pytest.raises(PermissionError, match='full analytics access'):
                read()
    with patch.object(auth, 'can_access_assistant', return_value='shared'), patch('lamb.teacher_access.teaches', return_value=True):
        with pytest.raises(PermissionError, match='full analytics access'):
            read()
    # A new teacher does not change assistant ownership. Moving a course
    # outside this organization invalidates the entire saved page.
    update("UPDATE QA_lti_activities SET owner_email='other' WHERE id=2")
    assert read()
    update("UPDATE QA_lti_activities SET organization_id=2 WHERE id=2")
    with pytest.raises(PermissionError):
        read()
    update("UPDATE QA_lti_activities SET organization_id=1 WHERE id=2")
    assert read()


def test_saved_page_rechecks_all_rows_and_the_original_source(analytics_pages):
    _, save, update, pages = analytics_pages
    read = save('analytics.chats', pages['analytics.chats'])
    assert read('/data/chats/0')
    update("UPDATE QA_lti_activities SET status='inactive' WHERE id=2")
    # A Creator chat with the same id is a different resource.
    update("INSERT INTO QA_lamb_chats VALUES ('second',42)")
    with pytest.raises(PermissionError):
        read('/data/chats/0')
    update("UPDATE QA_lti_activities SET status='active' WHERE id=2")
    assert read()
    update("UPDATE QA_lamb_chats SET assistant_id=99 WHERE id='internal'")
    with pytest.raises(PermissionError):
        read()


def test_recheck_after_page_is_rendered_and_before_return(analytics_pages):
    from lamb.aac import result_reader
    _, save, update, pages = analytics_pages
    read = save('analytics.report', pages['analytics.report'])
    make_page = result_reader.page

    def change_assignment(*args, **kwargs):
        page = make_page(*args, **kwargs)
        update("UPDATE QA_lti_activities SET status='inactive' WHERE id=2")
        return page

    with patch.object(result_reader, 'page', side_effect=change_assignment):
        with pytest.raises(PermissionError):
            read('/data/content')


def test_report_and_draft_recheck_their_identified_sources(analytics_pages):
    from creator_interface.analytics_router import require_report_activity_access
    from fastapi import HTTPException
    auth, _, update, _ = analytics_pages
    report = {'evidence': [{'source': 'activity', 'chat_id': 'first', 'identified': True}]}
    with pytest.raises(HTTPException):
        require_report_activity_access(auth, 42, report)
    update("UPDATE QA_activity_chat_reports SET display_name=NULL WHERE id='first'")
    with pytest.raises(HTTPException) as denied:
        require_report_activity_access(auth, 42, report)
    assert denied.value.status_code == 403
    report['evidence'][0].pop('identified')
    require_report_activity_access(auth, 42, report)


def test_old_cached_identity_fields_require_fresh_anonymous_results(analytics_pages):
    auth, save, _, _ = analytics_pages
    for setting in (False, True):
        auth.organization['config']['analytics'] = {'anonymize_users': setting}
        for who in ('1', 'Creator_1'):
            read = save('analytics.chat-detail', {'id': 'internal', 'source': 'lamb_internal',
                        'user': {'id': who, 'name': who, 'email': None}})
            with pytest.raises(PermissionError):
                read()
        anonymous = save('analytics.chat-detail', {'id': 'internal', 'source': 'lamb_internal',
                         'user': {'id': None, 'name': None, 'email': None}})
        assert anonymous()


def test_saved_page_rechecks_references_beyond_first_batch(analytics_pages):
    _, save, update, _ = analytics_pages
    # A report list may reference many classes. No limit on a single SQL query
    # should silently drop sources belonging to later reports.
    update('''WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<402)
              INSERT INTO QA_activity_chat_reports (id,assistant_id,activity_id)
              SELECT 'chat-'||i,42,1 FROM n''')
    chats = [{'id': f'chat-{i}', 'source': 'activity'} for i in range(1, 403)]
    read = save('analytics.chats', {'chats': chats})
    assert read('/data/chats/0')
    update("UPDATE QA_activity_chat_reports SET assistant_id=99 WHERE id='chat-402'")
    with pytest.raises(PermissionError):
        read('/data/chats/0')


def test_cached_names_need_current_permission(analytics_pages):
    _, save, update, pages = analytics_pages
    context = pages['analytics.analysis-context']
    context['conversations'][0]['originator'] = 'Learner'
    read = save('analytics.analysis-context', context)
    with pytest.raises(PermissionError):
        read()
    update("UPDATE QA_activity_chat_reports SET display_name=NULL WHERE id='first'")
    with pytest.raises(PermissionError):
        read()


@pytest.mark.parametrize('command,data', [
    ('analytics.analysis-context', {'conversations': [{'messages': []}]}),
    ('analytics.report', {'id': 'no-longer-saved'}),
    ('analytics.reports', [{'title': 'no id'}]),
    ('analytics.chats', {'chats': [{'id': 'first'}]}),
    ('analytics.chat-detail', {'messages': []}),
])
def test_analysis_page_without_verifiable_sources_requires_a_fresh_read(analytics_pages, command, data):
    _, save, _, _ = analytics_pages
    with pytest.raises(PermissionError):
        save(command, data)()


@pytest.mark.parametrize("limit", ["count", "bytes"])
@pytest.mark.parametrize("failure", ["write", "publish", "stamp"])
def test_failed_replacement_preserves_every_previous_result(store, monkeypatch, limit, failure):
    from lamb import private_storage

    before = [saved(store, {"data": str(i) * 700}) for i in range(2)]
    prior = {p: p.read_bytes() for p in store.folder.glob("*.json")}
    if limit == "count":
        monkeypatch.setattr(rs, "MAX_RESULTS", 2)
    else:
        monkeypatch.setattr(rs, "MAX_OWNER_BYTES", sum(len(data) for data in prior.values()))

    def interrupted(*args, **kwargs):
        raise OSError("storage interrupted")

    with monkeypatch.context() as fault:
        if failure == "write":
            fault.setattr(private_storage.os, "fsync", interrupted)
        elif failure == "publish":
            fault.setattr(private_storage, "sync_directory", interrupted)
        else:
            fault.setattr(rs.os, "utime", interrupted)
        with pytest.raises(OSError, match="storage interrupted"):
            saved(store, {"data": "x" * 800})

    assert {p: p.read_bytes() for p in store.folder.glob("*.json")} == prior
    assert [store.read(row["id"]) for row in before] == before
    assert not list(store.folder.glob(".pending-*"))
    latest = saved(store, {"data": "x" * 800})
    assert store.read(latest["id"]) == latest
    with pytest.raises(PermissionError):
        store.read(before[0]["id"])
    files = list(store.folder.glob("*.json"))
    assert len(files) <= rs.MAX_RESULTS
    assert sum(p.stat().st_size for p in files) <= rs.MAX_OWNER_BYTES


def test_reused_snapshot_identifier_cannot_overwrite_a_result(store, monkeypatch):
    earlier = saved(store, {"data": "first"})
    monkeypatch.setattr(rs.uuid, "uuid4", lambda: rs.uuid.UUID(earlier["id"]))
    with pytest.raises(ValueError):
        saved(store, {"data": "second"})
    assert store.read(earlier["id"]) == earlier


def test_concurrent_replacements_serialize_and_respect_both_caps(store, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(rs, "MAX_RESULTS", 5)
    monkeypatch.setattr(rs, "MAX_OWNER_BYTES", 5000)

    def save(index):
        payload = {"data": str(index).zfill(2) * 400}
        ref = store.save(payload, origin={"command": "help"})
        return ref["result_id"], payload

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = dict(pool.map(save, range(24)))

    files = list(store.folder.glob("*.json"))
    assert len(results) == 24
    assert 1 < len(files) <= rs.MAX_RESULTS
    assert sum(p.stat().st_size for p in files) <= rs.MAX_OWNER_BYTES
    assert all(store.read(p.stem)["payload"] == results[p.stem] for p in files)
    assert not list(store.folder.glob(".pending-*"))


@pytest.mark.parametrize("command", [
    "cases 42", "scenarios 42", "runs 42", "evaluations 42",
    "case-detail 7 42", "scenario-detail 7 42", "run-detail 7 42",
    "run-detail 7 --assistant 42", "run-detail 7 -a 42",
])
def test_saved_test_evidence_requires_the_current_assistant_grant(store, command):
    from lamb.aac.result_reader import read_result
    shell = LiteShell("", "fixture", "fixture@example.invalid", 1, user_id=1)
    payload = {"success": True, "data": {"id": 7, "assistant_id": 42, "evidence": "t" * 10000}}
    model = shell.model_result("lamb test " + command, payload)
    ref = model["context_result"]["result_id"]
    row = store.read(ref)
    assert row["origin"]["authority"] == {
        "version": 1, "resources": [{"kind": "assistant", "id": 42}]}
    auth = N(user={"id": 1}, organization={"id": 1, "config": {}},
             is_system_admin=False, is_org_admin=False)
    with patch("lamb.aac.brief.role_axes", return_value={"layers": ["creator"]}):
        auth.can_access_assistant = lambda resource: "shared" if resource == 42 else "none"
        with patch("lamb.teacher_access.explicitly_shared", return_value=True):
            assert read_result(auth, ref, "/data/id", 0)["value"] == 7
        # Same-org chat is still allowed after the grant is removed.
        with patch("lamb.teacher_access.explicitly_shared", return_value=False), pytest.raises(PermissionError):
            read_result(auth, ref, "/data/id", 0)
        auth.can_access_assistant = lambda resource: "owner" if resource == 7 else "none"
        with pytest.raises(PermissionError):
            read_result(auth, ref, "/data/id", 0)


@pytest.mark.parametrize("key,args,options", [
    ("test.run-detail", ["7"], {}),
    ("test.case-detail", ["7"], {"assistant": "42"}),
    ("test.scenario-detail", ["7", "99"], {}),
    ("test.runs", ["invalid"], {}),
    ("test.evaluations", ["0"], {}),
    ("analytics.chats", ["invalid"], {}),
    ("test.run", ["42"], {}),
])
def test_invalid_or_write_selector_cannot_borrow_a_row_identity(key, args, options):
    from lamb.aac.result_authority import authority
    assert authority(key, args, {"data": {"id": 7, "assistant_id": 42}}, options=options) is None
