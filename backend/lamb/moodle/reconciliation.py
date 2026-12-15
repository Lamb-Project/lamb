"""Match durable Moodle receipts to owner-scoped destination evidence. Never start a transfer."""
from dataclasses import dataclass

from .batch_status import load_batch, status
from .imports import store_for_runtime, load_receipt
from .transfer_evidence import inventory, reconcile_file
from .workload import require_destination


@dataclass(frozen=True)
class Reconcile:
    binding: dict
    batch_id: str | None = None
    import_id: str | None = None
    job_id: int | None = None


async def _destination(runtime, creation):
    from creator_interface.kb_server_manager import KBServerManager
    owner = runtime.store
    user = owner.db.get_creator_user_by_id(owner.owner_id)
    if not user or (user['id'],user['organization_id']) != (owner.owner_id,owner.organization_id):
        raise PermissionError('Batch owner changed')
    creator = dict(user,email=user['user_email'])
    try:
        evidence = await KBServerManager().moodle_destination(creation['request_id'], creator)
    except Exception:
        raise ConnectionError('Cannot verify the KB creation now. Leave the batch in place and check again later.') from None
    if (not isinstance(evidence,dict) or evidence.get('request_id') != creation['request_id']
            or evidence.get('owner') != str(owner.owner_id)
            or type(evidence.get('kb_id')) is not int or evidence['kb_id'] <= 0
            or not isinstance(evidence.get('name'),str) or not evidence['name']):
        return None
    return evidence


async def reconcile(prepared, http, runtime):
    storage = store_for_runtime(runtime)
    with storage.lock():
        if runtime.result_binding() != prepared.binding:
            raise PermissionError('Moodle connection changed before reconciliation')
        if prepared.import_id:
            receipt = load_receipt(runtime,prepared.import_id)
            if receipt['destination'].get('single_file'):
                from .direct_evidence import reconcile_direct
                if prepared.job_id is not None:
                    raise ValueError('Single files do not have a KB job ID')
                return reconcile_direct(runtime,storage,receipt,prepared.binding)
            require_destination(runtime,receipt['destination'])
            rows = None
            if not prepared.job_id and receipt['destination'].get('kb_id'):
                rows = await inventory(http,receipt['destination']['kb_id'])
            return await reconcile_file(runtime,storage,receipt,http,prepared.binding,
                                        rows=rows,explicit=prepared.job_id)
        ticket = load_batch(runtime,prepared.batch_id)
        creation = ticket.get('kb_creation') or {}
        if runtime.result_binding() != prepared.binding:
            raise PermissionError('Moodle connection changed before reconciliation')
        if creation.get('status') == 'outcome_unknown' and creation.get('request_id'):
            evidence = await _destination(runtime,creation)
            if runtime.result_binding() != prepared.binding:
                raise PermissionError('Moodle connection changed during reconciliation')
            if not evidence:
                return dict(status(runtime,ticket), note='Creation could not be verified. No files were sent. Check the KB directory. '
                            'If you can identify the owned KB, start a fresh review with --to kb ID. Do not repeat creation.')
            kid = evidence['kb_id']
            owner = runtime.store
            # A lost response can precede local registration. Insert only, never reassign.
            if not owner.db.get_kb_registry_entry(str(kid)):
                owner.db.register_kb(kb_id=str(kid), kb_name=evidence['name'], owner_user_id=owner.owner_id,
                                     organization_id=owner.organization_id, is_shared=False)
            require_destination(runtime,{'kb_id':kid})
            ticket['kb_creation'] = {'request_id':creation['request_id'],'status':'completed',
                                     'name':creation['name'],'kb_id':kid,'reconciled':True}
            storage.put('reviews',prepared.batch_id,ticket)
        current = status(runtime,ticket)
        unknown = [row['import_id'] for row in current['files'] if row['status']=='outcome_unknown']
        if unknown and current['destination'].get('kb_id'):
            require_destination(runtime,current['destination'])
            rows = await inventory(http,current['destination']['kb_id'])
            for identity in unknown:
                receipt = load_receipt(runtime,identity)
                if str(receipt['destination']['kb_id']) != str(current['destination']['kb_id']):
                    continue
                await reconcile_file(runtime,storage,receipt,http,prepared.binding,rows=rows)
        return status(runtime,ticket)
