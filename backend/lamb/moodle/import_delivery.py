"""Send approved Moodle documents to a Library through the Creator API.

The receipt is written before the upload. A Library keeps one copy of the same
file, so an upload whose reply was lost can be sent again.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
import uuid

import httpx

from .destination import in_library, require_library
from .imports import PreparedImport, public_receipt, same_import_account

WAIT_SECONDS = 30
LIMIT = 'library_import_limit'


def refused(error):
    """LAMB answered no, or the request never left. Any other failure may have reached the Library."""
    while error is not None:
        if getattr(error, 'status_code', None) in {400, 401, 403, 404, 405, 409, 413, 415, 422, 429}:
            return True
        if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
            return True
        error = error.__cause__
    return False


def limited(receipt):
    """The Library took nothing, because too many documents arrived lately. The same file can go later."""
    return receipt.get('status') == 'failed' and (receipt.get('result') or {}).get('problem') == LIMIT


def seconds_left(receipt):
    until = datetime.fromisoformat(receipt['result']['not_before'])
    return max(0.0, (until - datetime.now(timezone.utc)).total_seconds())


def _failed(receipt, store, message, problem=None):
    receipt.update(status='failed', result=dict(receipt['result'], message=message, **({'problem': problem} if problem else {})))
    store.put('receipts', receipt['import_id'], receipt)
    return public_receipt(receipt)


async def finish(receipt, store, http, runtime):
    """Wait for the Library to convert the document. Never uploads."""
    binding = runtime.result_binding()
    if not same_import_account(receipt['binding'], binding):
        raise PermissionError('Import belongs to a different Moodle site or account')
    if receipt['status'] != 'processing' or not in_library(receipt['destination']):
        return public_receipt(receipt)
    item = f"/creator/libraries/{receipt['destination']['library_id']}/items/{receipt['result']['item_id']}"
    for _ in range(WAIT_SECONDS):
        try:
            state = await http.get(item + '/status')
        except Exception as error:
            if getattr(error, 'status_code', None) != 404:
                raise
            return _failed(receipt, store, 'The document is no longer in the Library.')
        if state['status'] in {'ready', 'failed'}:
            break
        await asyncio.sleep(1)
    else:
        return dict(public_receipt(receipt), note='The Library is still converting this document.')
    if runtime.result_binding() != binding:
        raise PermissionError('Moodle connection changed. Check the import status before continuing.')
    if state['status'] == 'failed':
        return _failed(receipt, store, state.get('error_message') or 'The Library could not convert this document.',
                       state.get('problem'))
    earlier = receipt.get('earlier_item')
    if earlier and earlier != receipt['result']['item_id']:
        receipt['result']['earlier_document'] = await _earlier(receipt, earlier, http)
    receipt['status'] = 'completed'
    store.put('receipts', receipt['import_id'], receipt)
    return public_receipt(receipt)


async def _earlier(receipt, item_id, http):
    """A refresh keeps the earlier document. Tell the teacher who still uses it."""
    try:
        uses = await http.get(f"/creator/libraries/{receipt['destination']['library_id']}/uses", params={'item_id': item_id})
    except Exception:
        uses = {}
    return {'item_id': item_id, **uses,
            'note': 'The earlier document stays in the Library, and its Knowledge Bases still use it. '
                    'Add the new document to them, then remove the earlier one.'}


async def deliver(prepared, http, runtime):
    store = prepared.store
    with store.lock():
        if not isinstance(prepared, PreparedImport):
            # Reload inside the owner lock, not the snapshot read before it.
            return await finish(store.get('receipts', prepared.receipt['import_id']), store, http, runtime)
        data = prepared.data
        review_id = data['review']['review_id']
        ticket = store.get('reviews', review_id)
        import_id = ticket.get('import_id')
        if import_id:
            known = store.get('receipts', import_id)
            if known['status'] in {'processing', 'completed'} or (
                    known['status'] == 'failed' and not data.get('retry') and not limited(known)):
                return await finish(known, store, http, runtime)
        if runtime.result_binding() != data['binding']:
            raise PermissionError('Moodle connection changed before import')
        require_library(runtime, data['destination'])
        receipt = {k: v for k, v in data.items() if k not in {'content', 'retry'}}
        receipt.update(import_id=import_id or str(uuid.uuid4()), status='outcome_unknown', result={},
                       imported_at=datetime.now(timezone.utc).isoformat())
        store.put('receipts', receipt['import_id'], receipt)
        ticket['import_id'] = receipt['import_id']
        store.put('reviews', review_id, ticket)
        download, source = prepared.download, data['source']
        suffix = PurePosixPath(download.filename).suffix.lower()
        try:
            uploaded = await http.post(
                f"/creator/libraries/{data['destination']['library_id']}/upload",
                files={'file': (download.filename, download.content, download.content_type)},
                data={'plugin_name': 'simple_import' if suffix in {'.md', '.txt'} else 'markitdown_import',
                      'title': (source.get('source_path') or source['title']).strip('/')[:500],
                      'source_url': source['source_url']})
        except Exception as error:
            if getattr(error, 'reason', None) == LIMIT and error.retry_after:
                until = datetime.now(timezone.utc) + timedelta(seconds=error.retry_after)
                receipt['result'] = {'not_before': until.isoformat()}
                return _failed(receipt, store, 'The Library accepts no more documents for now. Nothing was imported. '
                               f'It accepts them again at {until:%Y-%m-%d %H:%M:%S} UTC.', LIMIT)
            if refused(error):
                return _failed(receipt, store, str(getattr(error, 'detail', None) or 'The Library did not accept this document.'))
            raise
        receipt.update(status='processing', result={k: uploaded[k] for k in ('item_id', 'already_present', 'title')})
        store.put('receipts', receipt['import_id'], receipt)
        return await finish(receipt, store, http, runtime)
