"""Report only progress that can still be made on an already approved Moodle batch."""
from collections import Counter

from .destination import LEGACY, in_library
from .import_delivery import limited
from .imports import public_receipt, same_import_account, store_for_runtime

ACTIONS = {
    'failed': 'Read the message. Use the retry command once the cause is solved, or import this file again.',
    'interrupted': 'The reply was lost. Resume the batch: the Library keeps one copy of the same file.',
    'unreadable': 'The local record is incomplete. Keep it for support and import this file again.',
    'source_changed': 'The source changed or is no longer available. Review just this file again.',
    'conversion_failed': 'Moodle content could not be prepared. Check this file and request a new review.',
    'retryable': 'Moodle or storage is temporarily unavailable. Resume once it is available.',
    'processing': 'The Library is still converting this file.',
    'not_started': 'Resume this approved file.',
}
PENDING = {'not_started', 'retryable', 'interrupted'}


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
    if child.get('reused'):  # Recorded before 1.0, when a Knowledge Base already had this file.
        return {'path': expected['path'], 'status': 'completed', 'duplicate': True, 'import_id': None, 'result': {}}
    import_id = child.get('import_id')
    receipt = storage.get('receipts', import_id) if import_id else None
    if receipt and (receipt.get('import_id') != import_id or not same_import_account(receipt['binding'], ticket['binding'])
                    or receipt.get('source',{}).get('course_id') != ticket['review']['source']['course_id']):
        raise ValueError('Mismatched batch receipt')
    shown = public_receipt(receipt) if receipt else {}
    result = shown.get('result') or {}
    blocked = ticket.get('blocked', {}).get(identity, 'not_started')
    state = shown.get('outcome') or blocked
    if state in {'interrupted', 'failed'} and blocked in {'source_changed', 'conversion_failed'}:
        state = blocked  # A second attempt found that this approval no longer holds.
    state = 'processing' if state == 'running' else state
    if state == 'failed' and limited(receipt):
        state = 'retryable'
    if state not in ACTIONS and state != 'completed':
        state = 'unreadable'
    row = {'path': expected['path'], 'status': state, 'import_id': import_id, 'result': receipt and result}
    if result.get('already_present'):
        row['duplicate'] = True
    if state in ACTIONS:
        row['action'] = (f"Resume the batch after {result['not_before']}. The approval stays valid."
                         if state == 'retryable' and result.get('not_before') else ACTIONS[state])
        row['reason'] = result.get('message') or state
    if state == 'failed':
        row['can_retry'] = True
    return row


def status(runtime, ticket):
    storage = store_for_runtime(runtime)
    review = ticket['review']
    files = []
    for index, expected in enumerate(review['files']):
        try:
            files.append(_file(storage, ticket, ticket['children'][index], index))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError):
            files.append({'path': expected.get('path') if isinstance(expected, dict) else None,
                          'status': 'unreadable', 'import_id': None, 'result': None, 'action': ACTIONS['unreadable']})
    counts = dict(Counter(f['status'] for f in files))
    states = set(counts)
    creation = ticket.get('library_creation')
    destination = review['destination']
    legacy = not in_library(destination)
    if creation and creation.get('library_id'):
        destination = {'library_id': creation['library_id'], 'name': creation['name']}
    if states == {'completed'}:
        outcome = 'completed'
    elif legacy or (creation and creation['status'] == 'failed'):
        outcome = 'terminal_partial' if 'completed' in states else 'failed'
    elif 'processing' in states:
        outcome = 'running'
    elif states & PENDING:
        outcome = 'retryable'
    else:
        outcome = 'terminal_partial' if 'completed' in states else 'failed'
    batch_id = review['review_id']
    can_continue = outcome in {'running', 'retryable'}
    result = {'batch_id': batch_id, 'status': 'completed' if outcome == 'completed' else 'partial',
              'outcome': outcome, 'can_continue': can_continue,
              'source': review['source'], 'destination': destination,
              **({'library_id': destination['library_id']} if destination.get('library_id') else {}),
              **({'library_creation': creation} if creation else {}),
              'files': files, 'counts': counts, 'skipped': review['skipped'],
              'next_command': 'moodle folder finish ' + batch_id if can_continue else None}
    if legacy:
        for row in files:
            row.pop('can_retry', None)
        return dict(result, note=LEGACY)
    from .batch_worker import stop_path
    if can_continue and stop_path(storage, batch_id).exists():
        result['stopped'] = True
    result['duplicate_count'] = sum(bool(row.get('duplicate')) for row in files)
    if creation and creation['status'] != 'completed':
        for row in files:
            row['action'] = creation['note']
    if any(row.get('can_retry') for row in files):
        result['retry_command'] = 'moodle folder retry ' + batch_id
    ready = [row['result']['item_id'] for row in files if row['status'] == 'completed']
    if ready:
        result['next_step'] = ('To let an assistant use these documents, add them to a Knowledge Base: '
                               f"kb add KB_ID {destination['library_id']} {' '.join(ready)}")
    return result
