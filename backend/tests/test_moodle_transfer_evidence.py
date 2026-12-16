"""Lost KB replies require independent, owner-scoped evidence."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, Mock
import uuid

import httpx
import pytest

from lamb.aac.liteshell.http_client import APIResponseError
from lamb.moodle.import_delivery import deliver, finish
from lamb.moodle.imports import load_receipt, visible_receipts
from lamb.moodle.reconciliation import Reconcile, reconcile
from lamb.moodle.transfer_evidence import inventory, matches
from tests.test_moodle_review_regressions import replacement


@pytest.fixture
def lost(tmp_path):
    prepared, rt, old, binding = replacement(tmp_path)
    http = N(post=AsyncMock(side_effect=httpx.ReadTimeout('unknown')),
             get=AsyncMock(), delete=AsyncMock())
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(deliver(prepared,http,rt,7))
    key = old['import_id']
    receipt = load_receipt(rt,key)
    provenance = json.loads(http.post.await_args.kwargs['data']['moodle_provenance'])
    assert receipt['status']=='outcome_unknown' and provenance['transfer_id']==receipt['transfer_id']
    row = {'id':44,'job_id':44,'status':'completed','collection_id':12,
           'plugin_params':{'moodle_provenance':provenance}}
    prior = {'id':43,'status':'completed','collection_id':12,
             'plugin_params':{'moodle_provenance':{'import_id':key,'source_hash':'old'}}}
    listing = {'items':[row],'total':1}
    def lookup(path, **kw):
        if path.endswith('/ingestion-jobs'):
            return listing
        if path.endswith('/43'):
            return prior
        return row
    http.get.side_effect = lookup
    def resolve(job_id=None):
        task = Reconcile(dict(binding),import_id=key,job_id=job_id)
        return asyncio.run(reconcile(task,http,rt))
    return N(rt=rt,old=old,storage=prepared.store,receipt=receipt,http=http,provenance=provenance,
             row=row,prior=prior,listing=listing,resolve=resolve,binding=binding,lookup=lookup,key=key)


def test_same_account_can_reconcile_after_rotation_but_only_approved_finish_retires_old(lost):
    lost.binding['generation'] += 1
    result = lost.resolve()
    assert result['status']=='replacement_ready' and result['can_continue']
    assert lost.http.get.await_count==3
    lost.http.delete.assert_not_awaited()
    def finish_now():
        return asyncio.run(finish(load_receipt(lost.rt,lost.key),lost.storage,lost.http,lost.rt))
    assert finish_now()['status']=='completed'
    assert finish_now()['revision']==2
    lost.http.delete.assert_awaited_once_with('/creator/knowledgebases/kb/12/files/43')
    assert lost.http.post.await_count==1


@pytest.mark.parametrize('bad', [
    'missing','import_id','transfer_id','source_hash','converted_hash','collection_id',
    'wrong_id','previous_id','inconsistent_ids','unusable_status','new_role','mismatched_read',
])
def test_unrelated_or_malformed_job_never_authorizes_cleanup(lost,bad):
    if bad=='missing':
        lost.row.pop('plugin_params')
    elif bad in lost.provenance:
        lost.provenance[bad]='other'
    elif bad=='collection_id':
        lost.row['collection_id']=13
    elif bad=='wrong_id':
        lost.row.update(id=45,job_id=45)
    elif bad=='previous_id':
        lost.row.update(id=43,job_id=43)
    elif bad=='inconsistent_ids':
        lost.row['job_id']=True
    elif bad=='unusable_status':
        lost.row['status']=[]
    elif bad=='new_role':
        lost.rt.store.db.get_kb_registry_entry=lambda _: None
        with pytest.raises(PermissionError):
            lost.resolve()
        lost.http.get.assert_not_awaited()
        return
    else:
        def different_after_list(path,**kw):
            return lost.listing if path.endswith('/ingestion-jobs') else dict(lost.row,plugin_params={})
        lost.http.get.side_effect=different_after_list
    result=lost.resolve(43 if bad=='previous_id' else None if bad=='mismatched_read' else 44)
    assert result['outcome']=='reconciliation_needed' and not result['can_continue']
    assert load_receipt(lost.rt,lost.key)==lost.receipt
    assert lost.http.post.await_count==1
    lost.http.delete.assert_not_awaited()


@pytest.mark.parametrize('change', ['collection','old_import','old_id','unknown','unrelated_revision'])
def test_unverified_old_document_leaves_both_files_intact(lost,change):
    if change=='collection':
        lost.prior['collection_id']=11
    elif change=='old_import':
        lost.prior['plugin_params']['moodle_provenance']['import_id']='other'
    elif change=='old_id':
        lost.prior['id']=44
    elif change=='unknown':
        lost.prior.clear()
    else:
        lost.storage.put('versions',lost.receipt['previous_version'],dict(lost.old,import_id=str(uuid.uuid4())))
    assert lost.resolve()['outcome']=='reconciliation_needed'
    assert load_receipt(lost.rt,lost.key)==lost.receipt
    lost.http.delete.assert_not_awaited()


def test_timeout_after_successful_delete_resolves_without_second_delete(lost):
    assert lost.resolve()['status']=='replacement_ready'
    lost.http.delete.side_effect=httpx.ReadTimeout('lost reply')
    def resume():
        return asyncio.run(finish(load_receipt(lost.rt,lost.key),lost.storage,lost.http,lost.rt))
    with pytest.raises(httpx.ReadTimeout):
        resume()
    def removed(path,**kw):
        if path.endswith('/43'):
            raise APIResponseError(404,'already absent')
        return lost.lookup(path,**kw)
    lost.http.get.side_effect=removed
    assert resume()['status']=='completed'
    assert resume()['revision']==2 and lost.http.delete.await_count==lost.http.post.await_count==1


@pytest.mark.parametrize('status',['deleted','cancelled','failed'])
def test_failed_new_job_restores_last_complete_revision(lost,status):
    lost.row['status']=status
    result=lost.resolve()
    assert result['status']=='failed' and result['previous_revision_retained']==1
    assert load_receipt(lost.rt,lost.key)==lost.old
    lost.http.delete.assert_not_awaited()


def test_lost_job_pending_requires_fresh_evidence_when_it_finishes(lost):
    lost.row['status']='pending'
    assert lost.resolve()['outcome']=='running'
    lost.row.update(status='completed',plugin_params={})
    result=asyncio.run(finish(load_receipt(lost.rt,lost.key),lost.storage,lost.http,lost.rt))
    assert not result['can_continue'] and result['outcome']=='reconciliation_needed'
    lost.http.delete.assert_not_awaited()


@pytest.mark.parametrize('change',['oversize','duplicate','partial','bad_rows','ambiguous'])
def test_incomplete_listing_requires_explicit_independent_job_evidence(lost,change):
    if change=='oversize':
        lost.listing.update(total=501)
    elif change=='duplicate':
        lost.listing.update(total=2,items=[lost.row,lost.row])
    elif change=='partial':
        lost.listing.update(total=2)
    elif change=='bad_rows':
        lost.listing.update(items=[None])
    else:
        lost.listing.update(total=2,items=[lost.row,dict(lost.row,id=45,job_id=45)])
    assert lost.resolve()['outcome']=='reconciliation_needed'
    assert lost.http.get.await_count==1
    assert lost.resolve(44)['status']=='replacement_ready'
    lost.http.delete.assert_not_awaited()


def test_job_inventory_bound_and_cursor():
    def page(_,params):
        offset = params['offset']
        assert params['limit']==100
        return {'total':500,'items':[{'id':i} for i in range(offset+1,offset+101)]}
    http=N(get=AsyncMock(side_effect=page))
    assert [r['id'] for r in asyncio.run(inventory(http,12))]==list(range(1,501))
    assert http.get.await_count==5


def test_pre_upgrade_attempt_requires_matching_timestamp(lost):
    legacy=deepcopy(lost.receipt)
    del legacy['transfer_id']
    assert matches(legacy,lost.row)
    lost.provenance['imported_at']='another attempt'
    assert not matches(legacy,lost.row)


def test_mixed_inventory_hides_revoked_courses_wrong_account_and_bad_receipts(lost):
    scope=Mock()
    def require(course):
        if course==20:
            raise PermissionError('revoked')
    scope.require_teacher.side_effect=require
    good={lost.key}
    for kind in ['wrong_user','missing','revoked','revoked','damaged','mismatch','valid']:
        key=str(uuid.uuid4())
        receipt=deepcopy(lost.old)
        receipt['import_id']=key
        if kind=='wrong_user':
            receipt['binding']['moodle_user_id']=99
        if kind=='missing':
            receipt.pop('binding')
        if kind=='revoked':
            receipt['source']['course_id']=20
        if kind=='mismatch':
            receipt['import_id']=lost.key
        if kind=='valid':
            good.add(key)
        lost.storage.put('receipts',key,receipt)
        if kind=='damaged':
            lost.storage.path('receipts',key).write_text('{')
    assert {row['import_id'] for row in visible_receipts(lost.rt,scope)}==good
    assert sorted(c.args[0] for c in scope.require_teacher.call_args_list)==[10,20]
