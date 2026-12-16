"""Direct document transfers need exactly one owner-relative verified reference."""
import asyncio
import io
from types import SimpleNamespace as N
import uuid
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException, UploadFile

from lamb.aac.files import owned_file
from lamb.aac.router import attach_file
from lamb.moodle.documents import Download
from lamb.moodle.document_sources import digest
from lamb.moodle.import_delivery import deliver
from lamb.moodle.imports import PreparedImport, load_receipt
from lamb.moodle.reconciliation import Reconcile, reconcile
from tests.test_moodle_review_regressions import replacement


def upload(data,uid,transfer_id):
    return attach_file(UploadFile(io.BytesIO(data),filename='lesson.md'),N(user={'id':uid}),transfer_id)


def test_attachment_identity_never_overwrites_an_existing_file(tmp_path,monkeypatch):
    monkeypatch.setattr('lamb.aac.files.ROOT',tmp_path)
    token=uuid.uuid4()
    first=asyncio.run(upload(b'first',7,token))
    with pytest.raises(HTTPException) as error:
        asyncio.run(upload(b'second',7,token))
    assert error.value.status_code==409
    other=asyncio.run(upload(b'other',8,token))
    assert owned_file(first['path'],7).read_bytes()==b'first'
    assert owned_file(other['path'],8).read_bytes()==b'other'
    assert len(list((tmp_path/'7').iterdir()))==1


@pytest.fixture
def direct(tmp_path,monkeypatch):
    monkeypatch.setattr('lamb.aac.files.ROOT',tmp_path/'uploads')
    monkeypatch.setattr('lamb.moodle.import_delivery.private_root',lambda:tmp_path/'private')
    prepared,rt,old,binding=replacement(tmp_path)
    storage=prepared.store
    def issue(body,previous=None):
        data={'binding':dict(binding),'destination':{'single_file':True},'source':old['source'],
              'review':{'source_hash':digest(body),'converted_hash':digest(body),'bytes':len(body),
                        'filename':'lesson.md'},'content':storage.encode(body),
              'originals':{'source':storage.encode(body)},'previous':previous}
        storage.review(data)
        return PreparedImport(Download('lesson.md',body,'text/markdown'),data,storage)
    first=issue(b'pines')
    saved=[]
    async def lose(endpoint,files,data):
        saved.append(await upload(files['file'][1],7,data['moodle_transfer_id']))
        raise httpx.ReadTimeout('upload reply lost')
    http=N(post=AsyncMock(side_effect=lose),delete=AsyncMock(),get=AsyncMock())
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(deliver(first,http,rt,7))
    key=storage.get('reviews',first.data['review']['review_id'])['import_id']
    receipt=load_receipt(rt,key)
    assert 'content' not in receipt and 'originals' not in receipt
    def check(job_id=None):
        return asyncio.run(reconcile(Reconcile(dict(binding),import_id=key,job_id=job_id),http,rt))
    def refresh():
        previous=load_receipt(rt,key)
        assert previous['status']=='completed'
        return asyncio.run(deliver(issue(b'maples',previous),http,rt,7))
    yield N(key=key,rt=rt,path=owned_file(saved[0]['path'],7),receipt=receipt,binding=binding,
            check=check,storage=storage,refresh=refresh)
    assert http.post.await_count==1
    http.delete.assert_not_awaited()
    http.get.assert_not_awaited()


@pytest.mark.parametrize('case',['changed','missing','symlink','wrong_user','legacy','wrong_job'])
def test_unverified_destination_is_never_accepted_or_rewritten(direct,case):
    p=direct.path
    if case=='changed':
        p.write_bytes(b'other')
    elif case=='missing':
        p.rename(p.with_suffix('.moved'))
    elif case=='symlink':
        p.rename(p.with_suffix('.moved'))
        p.symlink_to(p.with_suffix('.moved'))
    elif case=='wrong_user':
        direct.binding['moodle_user_id']+=1
        with pytest.raises(PermissionError):
            direct.check()
        return
    elif case=='legacy':
        direct.receipt.pop('transfer_id')
        direct.storage.put('receipts',direct.key,direct.receipt)
    else:
        with pytest.raises(ValueError,match='Single files'):
            direct.check(123)
        return
    assert direct.check()['outcome']=='reconciliation_needed'
    assert load_receipt(direct.rt,direct.key)['status']=='outcome_unknown'
    if case=='changed':
        assert p.read_bytes()==b'other'


def test_refresh_will_not_overwrite_an_unrelated_local_edit(direct):
    assert direct.check()['status']=='completed'
    direct.path.write_bytes(b'local')
    refused=direct.refresh()
    assert refused['status']=='failed' and refused['previous_revision_retained']==1
    assert direct.path.read_bytes()==b'local'


@pytest.mark.parametrize('point',['before_replace','after_replace','normal'])
def test_direct_refresh_recovery_uses_the_content_at_the_original_reference(direct,point):
    direct.binding['generation']+=1
    original=direct.check()
    assert original['status']=='completed' and original['result']['size']==5
    if point=='before_replace':
        with patch('lamb.moodle.import_delivery.tempfile',N(mkstemp=lambda **kw: (_ for _ in ()).throw(OSError('disk full')))):
            with pytest.raises(OSError):
                direct.refresh()
        failed=direct.check()
        assert failed['status']=='failed' and failed['previous_revision_retained']==1
        assert direct.path.read_bytes()==b'pines'
        assert load_receipt(direct.rt,direct.key)['status']=='completed'
        return
    if point=='after_replace':
        with patch('lamb.moodle.import_delivery.save_single_provenance',side_effect=OSError('disk full')):
            with pytest.raises(OSError):
                direct.refresh()
        done=direct.check()
    else:
        done=direct.refresh()
    assert done['status']=='completed' and done['result']['size']==6 and done['revision']==2
    assert done['result']['path']==original['result']['path']
    assert direct.path.read_bytes()==b'maples'
    assert list(direct.path.parent.iterdir())==[direct.path]
    assert direct.check()==done
