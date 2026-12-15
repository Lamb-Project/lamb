"""Verify job identity before attaching a lost response or retiring an older revision."""
import json

from lamb.aac.liteshell.http_client import APIResponseError
from .imports import public_receipt
from .workload import require_destination

PAGE = 100
MAX_PAGES = 5


def _object(value):
    if isinstance(value,str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value,dict) else {}


def job_id(job):
    if not isinstance(job,dict):
        return None
    jid = job.get('id',job.get('job_id'))
    return jid if (type(jid) is int and jid > 0 and type(job.get('job_id',jid)) is int
                   and job.get('job_id',jid)==jid) else None


def matches(receipt, job):
    if (not job_id(job) or str(job.get('collection_id')) != str(receipt['destination']['kb_id'])
            or job.get('status') not in ('pending','processing','completed','failed','cancelled','deleted')):
        return False
    source = _object(_object(job.get('plugin_params')).get('moodle_provenance'))
    review = receipt['review']
    if (not source or not review.get('source_hash') or source.get('import_id') != receipt['import_id']
            or source.get('source_hash') != review['source_hash']):
        return False
    if receipt.get('transfer_id'):
        return (source.get('transfer_id') == receipt['transfer_id']
                and bool(review.get('converted_hash')) and source.get('converted_hash') == review['converted_hash'])
    # Older LAMB transfers recorded a timestamp per attempt, even on refresh.
    return bool(receipt.get('imported_at') and receipt['imported_at']==source.get('imported_at'))


async def previous_is_safe(receipt, previous, http):
    """Return absent or verified. Any ambiguity leaves both revisions intact."""
    kid = receipt['destination']['kb_id']
    old = receipt['replaced_file_id']
    if str(old) == str(receipt['result']['file_registry_id']):
        return 'ambiguous'
    try:
        job = await http.get(f'/creator/knowledgebases/kb/{kid}/ingestion-jobs/{old}')
    except APIResponseError as error:
        if error.status_code != 404:
            raise
        return 'absent'
    if str(job_id(job)) != str(old) or str(job.get('collection_id')) != str(kid):
        return 'ambiguous'
    if job.get('status') == 'deleted':
        return 'absent'
    if (not previous or job.get('status') != 'completed'
            or previous.get('import_id') != receipt['import_id']
            or str(previous.get('result',{}).get('file_registry_id')) != str(old)
            or str(previous.get('destination',{}).get('kb_id')) != str(kid)):
        return 'ambiguous'
    if previous.get('transfer_id'):
        return 'verified' if matches(previous,job) else 'ambiguous'
    # Some first-generation receipts retained only the source digest.
    source = _object(_object(job.get('plugin_params')).get('moodle_provenance'))
    if (source.get('import_id') == receipt['import_id'] and previous['review'].get('source_hash')
            and source.get('source_hash') == previous['review']['source_hash']):
        return 'verified'
    return 'ambiguous'


async def inventory(http, kid):
    """Read one bounded snapshot. Missing/duplicate rows preclude inference from the list."""
    endpoint = f'/creator/knowledgebases/kb/{kid}/ingestion-jobs'
    total = None
    seen = {}
    for page in range(MAX_PAGES):
        reply = await http.get(endpoint, params={'limit':PAGE, 'offset':page*PAGE})
        if not isinstance(reply,dict):
            return None
        if total is None:
            total = reply.get('total')
        rows = reply.get('items')
        if (type(total) is not int or total < 0 or total > MAX_PAGES*PAGE or reply.get('total') != total
                or not isinstance(rows,list) or len(rows) != min(total-page*PAGE,PAGE)):
            return None
        for row in rows:
            key = job_id(row)
            if not key or key in seen:
                return None
            seen[key] = row
        if len(seen)==total:
            return list(seen.values())
    return None


async def reconcile_file(runtime, storage, receipt, http, binding, *, rows=None, explicit=None):
    """Update a private receipt only. Cleanup of old material still needs approved finish."""
    from .import_delivery import failed_attempt
    initial = public_receipt(receipt)
    if initial['outcome'] != 'reconciliation_needed' or receipt['destination'].get('single_file'):
        return initial
    require_destination(runtime,receipt['destination'])
    kid = receipt['destination']['kb_id']
    if explicit is None:
        candidates = [job_id(row) for row in (rows or []) if matches(receipt,row)]
        if len(candidates) != 1:
            return initial
        explicit = candidates[0]
    if type(explicit) is not int or explicit <= 0 or str(explicit) == str(receipt.get('replaced_file_id')):
        return initial
    try:
        job = await http.get(f'/creator/knowledgebases/kb/{kid}/ingestion-jobs/{explicit}')
    except APIResponseError as error:
        if error.status_code == 404:
            return initial
        raise
    if not matches(receipt,job) or job_id(job) != explicit:
        return initial
    if runtime.result_binding() != binding:
        raise PermissionError('Moodle connection changed during reconciliation')
    # Do not let an uncertain transfer attach to an older or unrelated job.
    checked = dict(receipt, result={'file_registry_id':explicit,'job_status':job['status'],'reconciled':True})
    checked.pop('needs_evidence',None)
    if job['status'] in {'failed','cancelled','deleted'}:
        require_destination(runtime,receipt['destination'])
        return failed_attempt(checked,storage)
    checked['status'] = 'processing'
    if job['status']=='completed':
        checked['status'] = 'completed'
        if checked.get('replaced_file_id'):
            previous = storage.get('versions',checked['previous_version'])
            verified = await previous_is_safe(checked,previous,http)
            if verified == 'ambiguous':
                return initial
            if verified == 'verified':
                checked['status'] = 'replacement_ready'
    require_destination(runtime,receipt['destination'])
    if runtime.result_binding() != binding:
        raise PermissionError('Moodle connection changed during reconciliation')
    storage.put('receipts',checked['import_id'],checked)
    return public_receipt(checked)
