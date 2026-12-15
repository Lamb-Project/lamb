"""Reconcile a direct import only from its exact owner-relative path and reviewed bytes."""
import os
from pathlib import PurePosixPath
import stat

from lamb.aac.files import MAX_BYTES, attachment_name, owned_file
from .document_sources import digest
from .imports import public_receipt


def expected_reference(receipt, owner_id):
    suffix = PurePosixPath(receipt['review']['filename']).suffix.lower()
    return f"{int(owner_id)}/{attachment_name(suffix,receipt['transfer_id'])}"


def verified_file(reference, owner_id, review):
    try:
        path = owned_file(reference,owner_id)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),'rb') as handle:
            info = os.fstat(handle.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES
                    or info.st_size != review.get('bytes')):
                return None
            if digest(handle.read(MAX_BYTES+1)) != review.get('converted_hash'):
                return None
            current = path.stat(follow_symlinks=False)
            if (current.st_dev,current.st_ino) != (info.st_dev,info.st_ino):
                return None
        return path
    except (OSError,ValueError):
        return None


def reconcile_direct(runtime,storage,receipt,binding):
    from .import_delivery import save_single_provenance, failed_attempt
    initial = public_receipt(receipt)
    if initial['outcome'] != 'reconciliation_needed' or not receipt.get('transfer_id'):
        return initial
    owner = runtime.store.owner_id
    previous = None
    if receipt.get('previous_version'):
        previous = storage.get('versions',receipt['previous_version'])
        if (previous.get('import_id') != receipt['import_id'] or previous.get('status') != 'completed'
                or previous.get('destination') != receipt['destination']
                or previous.get('revision') != receipt['revision']-1):
            return initial
        reference = previous['result']['path']
    else:
        reference = expected_reference(receipt,owner)
    review = receipt['review']
    matches = verified_file(reference,owner,review)
    unchanged = previous and not matches and verified_file(reference,owner,previous['review'])
    if runtime.result_binding() != binding:
        raise PermissionError('Moodle connection changed during file verification')
    if unchanged:
        refused = dict(receipt, result={'message':'The original file remains in place. Review the refresh again.'})
        return failed_attempt(refused,storage)
    if not matches:
        return initial
    result = {'path':reference, 'name':PurePosixPath(review['filename']).name, 'size':review['bytes'],
              'reconciled':True}
    verified = dict(receipt, status='completed', result=result)
    save_single_provenance(reference,verified)
    storage.put('receipts',receipt['import_id'],verified)
    return public_receipt(verified)
