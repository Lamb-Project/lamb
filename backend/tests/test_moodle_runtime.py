import json
import asyncio
from unittest.mock import patch
from urllib.parse import parse_qs
import respx
from httpx import Response
from cryptography.fernet import Fernet
from tests.test_moodle_store import stores
from lamb.moodle.runtime import MoodleRuntime
from lamb.moodle.secrets import TokenCipher
from lamb.aac.liteshell.shell import LiteShell,prepare_command
from lamb.aac.authorization import ActionAuthorizer


def runtime(stores):
    _,store=stores;cipher=TokenCipher(Fernet.generate_key());snap=store.snapshot()
    encrypted=cipher.encrypt('fixture',organization_id=1,owner_id=7,base_url='https://moodle.test')
    store.save({'base_url':'https://moodle.test','moodle_user_id':70,'username':'demo','token_encrypted':encrypted},expected_generation=snap['generation'],expected_policy=snap['policy'])
    return MoodleRuntime(store,cipher=cipher)


@respx.mock
def test_shell_read_uses_owner_and_disconnect_revokes_open_shell(stores):
    rt=runtime(stores)
    route=respx.post('https://moodle.test/webservice/rest/server.php').mock(return_value=Response(200,json=[]))
    shell=LiteShell('', '', 'fixture@test',1,user_id=7,moodle=rt,allowed_commands=rt.available())
    result=asyncio.run(shell.execute('moodle enrol my-courses'))
    assert result.success,result.error
    assert parse_qs(route.calls[0].request.content.decode())['userid']==['70']
    rt.store.disconnect()
    assert not asyncio.run(shell.execute('moodle enrol my-courses')).success
    assert len(route.calls)==1


@respx.mock
def test_readonly_allowlist_is_enforced_through_shell(stores):
    rt=runtime(stores)
    shell=LiteShell('', '', 'fixture@test',1,user_id=7,moodle=rt)
    from moodle_cli.services.enrol import EnrolService
    with patch.object(EnrolService,'get_my_courses',lambda self,userid:self.call('mod_forum_add_discussion',forumid=1)):
        result=asyncio.run(shell.execute('moodle enrol my-courses'))
    assert not result.success and 'read' in result.error.lower()
    assert not respx.calls


@respx.mock
def test_mid_request_disconnect_withholds_result(stores):
    rt=runtime(stores)
    def reply(request):
        rt.store.disconnect()
        return Response(200,json=[])
    respx.post('https://moodle.test/webservice/rest/server.php').mock(side_effect=reply)
    shell=LiteShell('', '', 'fixture@test',1,user_id=7,moodle=rt)
    assert not asyncio.run(shell.execute('moodle enrol my-courses')).success


def test_cache_commands_parse_and_have_read_policy():
    key,_,params,_=prepare_command('moodle sync 10 --section forums')
    assert key=='moodle.sync' and params=={'course_id':10,'section':'forums'}
    assert ActionAuthorizer().check(key)=='auto'
    key,_,params,_=prepare_command('moodle cache show 10 --section forums')
    assert key=='moodle.cache.show' and params['course_id']==10
    assert ActionAuthorizer().check('moodle.forum.reply')=='ask'


def test_dynamic_capability_is_appended_only_when_changed(stores):
    from types import SimpleNamespace
    from lamb.moodle.runtime import attach_to_agent
    rt=runtime(stores)
    agent=SimpleNamespace(shell=SimpleNamespace(allowed_commands={'assistant.get'}),skill_state={},conversation=[],model='fixture-driver')
    attach_to_agent(agent,rt.store)
    assert 'moodle.sync' in agent.shell.allowed_commands
    assert 'moodle.forum.reply' not in agent.shell.allowed_commands
    first=list(agent.conversation)
    attach_to_agent(agent,rt.store)
    assert agent.conversation==first
    assert 'fixture-driver' in first[0]['content']
    rt.store.disconnect();attach_to_agent(agent,rt.store)
    assert agent.shell.allowed_commands=={'assistant.get'}
    assert len(agent.conversation)==2 and 'unavailable' in agent.conversation[-1]['content']


def test_fresh_session_hears_once_that_moodle_is_not_connected(stores):
    """GDE05, 2 December JAP: an account that never connected Moodle got no Moodle text at all."""
    from types import SimpleNamespace
    from lamb.moodle.runtime import attach_to_agent
    _,store=stores
    agent=SimpleNamespace(shell=SimpleNamespace(allowed_commands={'assistant.get'}),skill_state={},conversation=[],model='fixture-driver')
    attach_to_agent(agent,store)
    assert agent.shell.allowed_commands=={'assistant.get'}
    assert len(agent.conversation)==1
    text=agent.conversation[0]['content']
    assert 'no Moodle connection' in text and 'Moodle page' in text
    attach_to_agent(agent,store)
    assert len(agent.conversation)==1, 'said once, not every turn'


def test_organization_without_moodle_adds_nothing(stores):
    from types import SimpleNamespace
    from lamb.moodle.runtime import attach_to_agent
    db,store=stores
    with db.get_connection() as c:
        c.execute("UPDATE organizations SET config=? WHERE id=1",(json.dumps({'moodle':{'enabled':False,'base_url':'https://moodle.test'}}),))
    agent=SimpleNamespace(shell=SimpleNamespace(allowed_commands={'assistant.get'}),skill_state={},conversation=[],model='fixture-driver')
    attach_to_agent(agent,store)
    assert agent.conversation==[]


def test_read_only_capability_names_the_organization_setting(stores):
    """GDE06, 2 December JAP: the model was told only "read-only" and never why."""
    from types import SimpleNamespace
    from lamb.moodle.runtime import attach_to_agent
    from lamb.moodle.workflow import render_permissions
    rt=runtime(stores)
    agent=SimpleNamespace(shell=SimpleNamespace(allowed_commands={'assistant.get'}),skill_state={},conversation=[],model='fixture-driver')
    attach_to_agent(agent,rt.store)
    assert 'read-only (Moodle writes are disabled for this organization)' in agent.conversation[0]['content']
    facts=agent.skill_state['moodle_capability']
    limits=render_permissions('', facts['commands'], facts['write_limit'])
    assert 'Forum posting is unavailable in this session (Moodle writes are disabled for this organization)' in limits


def _fresh_agent():
    from types import SimpleNamespace
    return SimpleNamespace(shell=SimpleNamespace(allowed_commands={'assistant.get'}),skill_state={},conversation=[],model='fixture-driver')


def test_a_malformed_saved_connection_degrades_instead_of_failing(stores):
    from lamb.moodle.runtime import attach_to_agent
    db,store=stores
    with db.get_connection() as c:
        c.execute("UPDATE Creator_users SET user_config=? WHERE id=7",(json.dumps({'moodle_connection':{'base_url':'not a url ?x=1','username':'demo'}}),))
    agent=_fresh_agent()
    attach_to_agent(agent,store)
    assert agent.shell.allowed_commands=={'assistant.get'}
    assert 'not valid for this organization' in agent.conversation[0]['content']


def test_a_disconnected_account_is_not_told_it_never_connected(stores):
    from lamb.moodle.runtime import attach_to_agent
    rt=runtime(stores)
    agent=_fresh_agent()
    attach_to_agent(agent,rt.store)
    rt.store.disconnect();attach_to_agent(agent,rt.store)
    text=agent.conversation[-1]['content']
    assert 'no Moodle connection' in text and 'not connected Moodle yet' not in text


def test_an_administrator_acting_as_the_creator_is_not_sent_to_connect(stores):
    from lamb.moodle.runtime import attach_to_agent
    _,store=stores
    agent=_fresh_agent()
    with patch('lamb.services.takeover.active_takeover',return_value={'admin':'a'}):
        attach_to_agent(agent,store)
    assert 'Only the creator can connect Moodle' in agent.conversation[0]['content']


def test_grade_writes_on_and_forum_off_is_not_called_read_only(stores):
    from lamb.moodle.runtime import attach_to_agent
    db,_=stores
    with db.get_connection() as c:
        c.execute("UPDATE organizations SET config=? WHERE id=1",(json.dumps({'moodle':{'enabled':True,'base_url':'https://moodle.test','mode':'full','allow_grade_write':True,'write_groups':[]}}),))
    rt=runtime(stores)
    agent=_fresh_agent()
    attach_to_agent(agent,rt.store)
    text=agent.conversation[0]['content']
    assert 'forum writes off (Forum writes are not enabled by your organization)' in text and 'read-only (' not in text
