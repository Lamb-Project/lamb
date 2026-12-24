"""Report only progress that can still be made on an already approved Moodle batch."""
from collections import Counter

from .imports import public_receipt, same_import_account, store_for_runtime

ACTIONS = {
    'failed': 'Review the refusal or failed KB job. Start a new review for this file only after correcting it.',
    'outcome_unknown': 'Check the destination job against this import ID. Do not upload the file again.',
    'prior_unverified': 'Inspect the prior KB job for this document before starting a new import.',
    'unreadable': 'The local record is incomplete. Check the destination and preserve the record for support.',
    'source_changed': 'The source changed or is no longer available. Review just this file again.',
    'conversion_failed': 'Local validation, conversion or splitting failed. Check this file and request a new review.',
    'retryable': 'Source or storage is temporarily unavailable. Resume only after it becomes available.',
    'processing': 'Check the KB job again after it completes.',
    'replacement_ready': 'Verify the old file before finishing the replacement.',
    'not_started': 'Resume this approved file.',
}
PENDING = {'not_started', 'retryable', 'processing', 'replacement_ready'}
RECONCILE = {'outcome_unknown', 'unreadable', 'prior_unverified'}


def load_batch(runtime, batch_id):
    ticket = store_for_runtime(runtime).get('reviews', batch_id)
    if (ticket.get('key') not in {'import.folder', 'import.course'} or not ticket.get('approved')
            or ticket.get('review', {}).get('review_id') != batch_id
            or not same_import_account(ticket['binding'], runtime.result_binding())):
        raise PermissionError('Unknown approved folder or course batch for this Moodle account')
    return ticket


def _file(storage, ticket, identity, index):
    expected = ticket['review']['files'][index]
    child = storage.get('reviews', identity)
    if (identity in ticket['children'][:index] or child['review']['review_id'] != identity or not same_import_account(child['binding'], ticket['binding'])
            or {k:v for k,v in child['review'].items() if k not in {'review_id','expires_at'}} !=
               {k:v for k,v in expected.items() if k != 'path'}
            or child['source']['source_path'] != expected['path']):
        raise ValueError('Mismatched batch file')
    if child.get('reused'):
        saved = child['reused']
        from .course_history import saved_match
        if (child.get('import_id') or child.get('key') != 'import.course-item'
                or ticket.get('key') != 'import.course'
                or saved != saved_match(child, saved['import_id'], saved['file_registry_id'])):
            raise ValueError('Mismatched duplicate')
        return {'path':expected['path'], 'status':'completed', 'duplicate':True, 'import_id':saved['import_id'],
                'result':{'duplicate':True, 'file_registry_id':saved['file_registry_id'], 'job_status':'completed',
                          'status':'completed', 'message':'Already imported. The existing document was kept.'}}
    import_id = child.get('import_id')
    receipt = storage.get('receipts', import_id) if import_id else None
    if receipt and (receipt.get('import_id') != import_id or not same_import_account(receipt['binding'], ticket['binding'])
                    or receipt.get('source',{}).get('course_id') != ticket['review']['source']['course_id']):
        raise ValueError('Mismatched batch receipt')
    result = public_receipt(receipt)['result'] if receipt else None
    state = receipt['status'] if receipt else ticket.get('blocked', {}).get(identity, 'not_started')
    if receipt and receipt.get('needs_evidence'):
        state = 'outcome_unknown'
    if child.get('failed_result') and not receipt:
        state = 'failed'
    if state not in ACTIONS and state != 'completed':
        state = 'unreadable'
    row = {'path':expected['path'], 'status':state, 'import_id':import_id, 'result':result}
    if state == 'failed' and receipt and receipt.get('refused_before_upload'):
        row['can_retry'] = True
    if state == 'outcome_unknown' and import_id:
        row['reconcile_command'] = 'moodle import reconcile ' + import_id
    if state in ACTIONS:
        row['action'] = 'Use the batch retry command after correcting the refusal.' if row.get('can_retry') else ACTIONS[state]
        row['reason'] = (result or {}).get('job_status') or state
    return row


def status(runtime, ticket):
    storage = store_for_runtime(runtime)
    review = ticket['review']
    files = []
    for index, expected in enumerate(review['files']):
        try:
            files.append(_file(storage, ticket, ticket['children'][index], index))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError):
            files.append({'path':expected.get('path') if isinstance(expected, dict) else None,
                          'status':'unreadable', 'import_id':None, 'result':None, 'action':ACTIONS['unreadable']})
    counts = dict(Counter(f['status'] for f in files))
    creation = ticket.get('kb_creation')
    if creation:
        creation = {k:v for k,v in creation.items() if k != 'request_id'}
    destination = review['destination']
    if creation and creation.get('kb_id'):
        destination = {'single_file':False, 'kb_id':creation['kb_id'], 'name':destination['new_kb']}
    states = set(counts)
    if creation and creation['status'] != 'completed':
        outcome = 'failed' if creation['status'] == 'failed' else 'reconciliation_needed'
    elif states == {'completed'}:
        outcome = 'completed'
    elif states & {'processing', 'replacement_ready'}:
        outcome = 'running'
    elif states & PENDING:
        outcome = 'retryable'
    elif states & RECONCILE:
        outcome = 'reconciliation_needed'
    elif 'completed' in states:
        outcome = 'terminal_partial'
    else:
        outcome = 'failed'
    can_continue = outcome in {'running','retryable'}
    # Preserve the existing all-files completion flag for older agents.
    result = {'batch_id':review['review_id'], 'status':'completed' if outcome == 'completed' else 'partial',
              'outcome':outcome, 'can_continue':can_continue,
              'source':review['source'], 'destination':destination,
              **({'kb_creation':creation} if creation else {}),
              'files':files, 'counts':counts, 'skipped':review['skipped'],
              'next_command':'moodle folder finish ' + review['review_id'] if can_continue else None}
    from .batch_worker import stop_path
    if can_continue and stop_path(storage, review['review_id']).exists():
        result['stopped'] = True
    if ticket.get('key') == 'import.course':
        result['duplicate_count'] = sum(bool(row.get('duplicate')) for row in files)
    if creation and creation['status'] != 'completed':
        for row in files:
            row['action'] = creation.get('note', 'Inspect the destination before continuing.')
    if any(row.get('can_retry') for row in files):
        result['retry_command'] = 'moodle folder retry ' + review['review_id']
    if 'outcome_unknown' in states:
        result['reconcile_command'] = 'moodle folder reconcile ' + review['review_id']
    if outcome == 'reconciliation_needed' and (ticket.get('kb_creation') or {}).get('status') == 'outcome_unknown':
        if ticket['kb_creation'].get('request_id'):
            result['reconcile_command'] = 'moodle folder reconcile ' + review['review_id']
    return result
