"""Deliver approved bytes through existing authenticated Creator APIs.

Receipts are written before side effects. Retrying a review never uploads twice.
An interrupted upload with no returned job id is explicitly outcome-unknown.
"""
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import PurePosixPath
import tempfile
import uuid
from .documents import CONVERT_TYPES
from .imports import PreparedImport, public_receipt, same_import_account
from .document_sources import digest, public_source
from .storage import ensure_private, private_root


def save_single_provenance(reference, receipt):
    root = ensure_private(private_root() / 'import-citations')
    target = root / (digest(reference) + '.json')
    payload = {'reference': reference, 'converted_hash': receipt['review']['converted_hash'], 'source': public_source(receipt['source'])}
    fd, temporary = tempfile.mkstemp(dir=root)
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(payload, out); out.flush(); os.fsync(out.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def failed_attempt(receipt, store):
    """Keep failure evidence and restore the last completed revision, if any."""
    receipt['status'] = 'failed'
    result = public_receipt(receipt)
    previous_id = receipt.get('previous_version')
    if previous_id:
        previous = store.get('versions', previous_id)
        store.put('versions', str(uuid.uuid4()), receipt)
        store.put('receipts', receipt['import_id'], previous)
        result['previous_revision_retained'] = previous['revision']
    else:
        store.put('receipts', receipt['import_id'], receipt)
    review_id = receipt.get('review', {}).get('review_id')
    if review_id:
        ticket = store.get('reviews', review_id)
        ticket['failed_result'] = result
        store.put('reviews', review_id, ticket)
    return result


def definite_refusal(error):
    import httpx
    while error is not None:
        if getattr(error, 'status_code', None) in {400, 401, 403, 404, 405, 413, 415, 422}:
            return True
        if getattr(error, 'status_code', None) == 503 and getattr(error, 'detail', None) == 'KB server is not available':
            return True  # Creator's explicit pre-ingestion availability refusal.
        if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
            return True  # Request was not sent. Read/write timeouts stay unknown.
        error = error.__cause__
    return False


async def finish(receipt, store, http, runtime):
    binding = runtime.result_binding()
    if not same_import_account(receipt['binding'], binding):
        raise PermissionError('Import belongs to a different Moodle site or account')
    if receipt.get('needs_evidence'): return public_receipt(receipt)
    if receipt['status'] == 'completed': return public_receipt(receipt)
    if receipt['status'] == 'failed': return public_receipt(receipt)
    if receipt['status'] not in {'processing', 'replacement_ready'}:
        return dict(public_receipt(receipt), note='Import outcome needs inspection before retrying. No second upload was started.')
    kid = receipt['destination']['kb_id']
    job_id = receipt['result']['file_registry_id']
    for _ in range(15):
        job = await http.get(f'/creator/knowledgebases/kb/{kid}/ingestion-jobs/{job_id}')
        if receipt.get('replaced_file_id') or receipt['result'].get('reconciled'):
            from .transfer_evidence import matches, job_id as verified_id
            if not matches(receipt,job) or str(verified_id(job)) != str(job_id):
                receipt['needs_evidence'] = 'new_identity_unverified'
                store.put('receipts',receipt['import_id'],receipt)
                return public_receipt(receipt)
        if job['status'] == 'completed': break
        if job['status'] in {'failed', 'cancelled', 'deleted'}:
            receipt['result']['job_status'] = job['status']
            return failed_attempt(receipt, store)
        await asyncio.sleep(2)
    else:
        return dict(public_receipt(receipt), next_command='moodle import finish ' + receipt['import_id'],
                    note='Ingestion is still running. Previous content remains in place. Finish after the job completes.')
    if runtime.result_binding() != binding:
        raise PermissionError('Moodle connection changed. Ingestion may have completed; previous content was not removed.')
    old = receipt.get('replaced_file_id')
    if old:
        receipt['status'] = 'replacement_ready'
        store.put('receipts', receipt['import_id'], receipt)
        from .transfer_evidence import previous_is_safe
        previous = store.get('versions',receipt['previous_version']) if receipt.get('previous_version') else None
        check = await previous_is_safe(receipt, previous, http)
        if check == 'ambiguous':
            receipt['needs_evidence'] = 'previous_identity_unverified'
            store.put('receipts',receipt['import_id'],receipt)
            return dict(public_receipt(receipt), note='Previous file identity could not be verified. No file was deleted. Inspect the KB and reconcile before finishing.')
        if check == 'verified':
            if runtime.result_binding() != binding:
                raise PermissionError('Moodle connection changed before replacement cleanup')
            if receipt.get('transfer_id'):
                from .workload import require_destination
                require_destination(runtime,receipt['destination'])
            await http.delete(f'/creator/knowledgebases/kb/{kid}/files/{old}')
    receipt['status'] = 'completed'
    receipt['result']['job_status'] = 'completed'
    store.put('receipts', receipt['import_id'], receipt)
    return public_receipt(receipt)


async def deliver(prepared, http, runtime, owner_id, *, course_history=None):
    store = prepared.store
    with store.lock():
        if not isinstance(prepared, PreparedImport):
            # Reload inside the owner lock, not the snapshot read before it.
            return await finish(store.get('receipts', prepared.receipt['import_id']), store, http, runtime)
        data = prepared.data
        review_id = data['review']['review_id']
        ticket = store.get('reviews', review_id)
        prior_id = data.pop('retry_failure_id', None)
        if prior_id and ticket.get('import_id') == prior_id and ticket.get('failed_result'):
            previous_receipt = store.get('receipts', prior_id)
            if (previous_receipt['status'] != 'failed' or not previous_receipt.get('refused_before_upload')
                    or previous_receipt['review'] != data['review']):
                raise PermissionError('This upload cannot be retried safely')
            # Keep the old failure receipt. Only the new attempt supersedes the ticket.
            ticket.pop('failed_result')
            ticket.pop('import_id')
        if ticket.get('failed_result'): return ticket['failed_result']
        if ticket.get('import_id'):
            return await finish(store.get('receipts', ticket['import_id']), store, http, runtime)
        if runtime.result_binding() != data['binding']:
            raise PermissionError('Moodle connection changed before import')
        from .workload import require_destination
        require_destination(runtime, data['destination'])
        if course_history is not None and data['key'] == 'import.course-item' and not data.get('previous'):
            same = ticket.get('reused') or await course_history.find(store, data, http, runtime)
            if same:
                # Record the approved decision on this ticket, never mutate or
                # take over the previous import's refresh/recovery lifecycle.
                ticket['reused'] = same
                store.put('reviews', review_id, ticket)
                return dict(same, status='completed', duplicate=True)
        previous = data.get('previous')
        previous_version = None
        import_id = previous['import_id'] if previous else str(uuid.uuid4())
        if previous:
            current = store.get('receipts', import_id)
            if current['revision'] != previous['revision'] or current['status'] != 'completed':
                raise PermissionError('Another replacement changed this import; review again')
            previous_version = str(uuid.uuid4())
            store.put('versions', previous_version, current)
        # The reviewed hashes and provenance are sufficient for checking and refresh.
        receipt = {k: v for k,v in data.items() if k not in {'previous','content','originals'}}
        receipt.update(import_id=import_id, revision=(previous['revision'] + 1 if previous else 1),
            status='outcome_unknown', imported_at=datetime.now(timezone.utc).isoformat(), result={})
        receipt['transfer_id'] = str(uuid.uuid4())
        if previous_version: receipt['previous_version'] = previous_version
        if previous and not data['destination']['single_file']:
            receipt['replaced_file_id'] = previous['result']['file_registry_id']
        # Record the operation before issuing a potentially irreversible write.
        store.put('receipts', import_id, receipt)
        ticket['import_id'] = import_id
        store.put('reviews', review_id, ticket)
        if runtime.result_binding() != data['binding']:
            receipt['result'] = {'message': 'Connection changed before any import was sent.'}
            failed_attempt(receipt, store)
            raise PermissionError('Moodle connection changed before import')
        try:
            download = prepared.download
            if data['destination']['single_file']:
                from .direct_evidence import expected_reference, verified_file
                if owner_id != runtime.store.owner_id:
                    raise PermissionError('Moodle file owner changed')
                if previous:
                    reference = current['result']['path']
                    target = verified_file(reference,owner_id,current['review'])
                    if not target:
                        receipt['result'] = {'message':'The original file changed or is unavailable. No file was overwritten.'}
                        return failed_attempt(receipt,store)
                    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix='.moodle-')
                    try:
                        with os.fdopen(fd, 'wb') as out:
                            out.write(download.content); out.flush(); os.fsync(out.fileno())
                        from lamb.private_storage import sync_directory
                        os.replace(temporary, target)
                        sync_directory(target.parent)
                    finally:
                        if os.path.exists(temporary): os.unlink(temporary)
                    result = dict(current['result'], size=len(download.content), name=download.filename)
                    result.pop('reconciled',None)
                else:
                    reference = expected_reference(receipt,owner_id)
                    result = await http.post('/creator/aac/files',
                        files={'file': (download.filename, download.content, download.content_type)},
                        data={'moodle_transfer_id':receipt['transfer_id']})
                    if result.get('path') != reference or not verified_file(reference,owner_id,data['review']):
                        raise ValueError('Uploaded file could not be verified. Reconcile this import before continuing.')
                receipt.update(status='completed', result=result)
                save_single_provenance(result['path'], receipt)
            else:
                suffix = PurePosixPath(download.filename).suffix.lower()
                plugin = 'markitdown_ingest' if suffix in CONVERT_TYPES else 'simple_ingest'
                from .ingestion import configuration, DEFAULTS
                ingestion = configuration({}, previous=data['review'].get('ingestion'))
                kid = data['destination']['kb_id']
                provenance = dict(public_source(data['source']), imported_at=receipt['imported_at'],
                                  source_hash=data['review']['source_hash'], import_id=import_id,
                                  converted_hash=data['review']['converted_hash'], transfer_id=receipt['transfer_id'])
                result = await http.post(f'/creator/knowledgebases/kb/{kid}/plugin-ingest-file',
                    files={'file': (download.filename, download.content, download.content_type)},
                    data={'plugin_name': plugin, 'citation': data['source']['source_url'],
                          'moodle_provenance': json.dumps(provenance),
                          'moodle_workload': json.dumps(data['review']['workload']),
                          **{key: str(ingestion[key]) for key in DEFAULTS}})
                if result.get('status') == 'error' or not result.get('file_registry_id'):
                    raise ValueError('KB did not return an ingestion job. Import outcome is unknown; inspect the KB before retrying.')
                receipt.update(status='processing', result=result)
        except Exception as error:
            if definite_refusal(error):
                receipt['refused_before_upload'] = True
                receipt['result'] = {'message': 'Destination refused the import before ingestion.'}
                return failed_attempt(receipt, store)
            raise
        store.put('receipts', import_id, receipt)
        return await finish(receipt, store, http, runtime)
