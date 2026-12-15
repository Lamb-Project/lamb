"""A missing acknowledgement never authorizes a second create or upload."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest

from lamb.aac.liteshell.shell import LiteShell
from tests.test_moodle_batch_resume import run, reconnect
from tests.test_moodle_folder_new_kb import prepare
from tests.test_moodle_folders import folder
from tests.test_moodle_store import stores


@pytest.mark.parametrize('case',['different_request','different_owner','bad_id','unverified','unrelated','recover'])
def test_private_reconciliation_requires_matching_request_creator_site_and_verified_index(folder, case):
    rt, _, download = folder
    shell = LiteShell('', '', 'fixture', 1, user_id=7, moodle=rt)
    http = SimpleNamespace(post=AsyncMock(side_effect=httpx.ReadTimeout('unknown')))
    shell._http_client = http
    cmd, review = prepare(rt)
    lost = run(shell,cmd,confirmed=True,review=review)
    assert lost['outcome']=='reconciliation_needed' and not lost['can_continue']
    identity = http.post.await_args.kwargs['json']['metadata']['moodle_creation_id']
    assert identity not in json.dumps(lost)
    shell.moodle = reconnect(rt)
    evidence = {'kb_id':48,'name':'readings','owner':'7','request_id':identity}
    entry = {'organization_id':1,'owner_user_id':7}
    if case=='different_request': evidence['request_id']='other'
    if case=='different_owner': evidence['owner']='8'
    if case=='bad_id': evidence['kb_id']=True
    if case=='unverified': evidence=None
    if case=='unrelated': entry['owner_user_id']=8
    rt.store.db.get_creator_user_by_id = lambda uid: {'id':uid,'user_email':'teacher@example.invalid','organization_id':1}
    rt.store.db.get_kb_registry_entry = Mock(return_value=entry)
    rt.store.db.register_kb = Mock(side_effect=AssertionError('never overwrite an existing registration'))
    n = len(download.calls)
    with patch('creator_interface.kb_server_manager.KBServerManager.moodle_destination',
               new=AsyncMock(return_value=evidence)) as lookup:
        reply = asyncio.run(shell.execute(lost['reconcile_command']))
        assert http.post.await_count==1 and len(download.calls)==n
        lookup.assert_awaited_once()
        if case=='unrelated':
            assert not reply.success
        elif case!='recover':
            assert reply.success and not reply.data['can_continue']
        else:
            assert reply.success and reply.data['destination']['kb_id']==48
            assert reply.data['outcome']=='retryable' and reply.data['kb_creation']['reconciled']
            assert run(shell,lost['reconcile_command']) == reply.data
            lookup.assert_awaited_once()
        rt.store.db.register_kb.assert_not_called()
