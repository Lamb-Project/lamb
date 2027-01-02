"""The Library that receives Moodle documents, and the limits of one import."""

MAX_INVENTORY = 4096
MAX_MODULES = 100
LEGACY = ('This import went to an old Knowledge Base or to a single-file assistant, which no longer take documents. '
          'Import the document again into a Library with --library ID.')


def in_library(destination):
    return bool(destination.get('library_id') or destination.get('new_library'))


def require_library(runtime, destination):
    """Teachers import into their own Library. One that is shared with them is not enough."""
    if not in_library(destination):
        raise ValueError(LEGACY)
    if not destination.get('library_id'):
        return None
    owner = runtime.store
    entry = owner.db.get_library(destination['library_id'])
    if (not entry or entry.get('status') != 'active'
            or (entry['organization_id'], entry['owner_user_id']) != (owner.organization_id, owner.owner_id)):
        raise PermissionError('Select a Library you own in this organization')
    return entry


def destination_for(runtime, params):
    if params.get('new_library'):
        return {'new_library': params['new_library'], 'description': params.get('description', '')}
    entry = require_library(runtime, {'library_id': params['library']})
    return {'library_id': params['library'], 'name': entry['name']}


def require_new_name(runtime, params):
    """Before approval only. Afterwards the name leads back to the Library that was created."""
    owner = runtime.store
    if params.get('new_library') and any(
            row['name'] == params['new_library'] and row['owner_user_id'] == owner.owner_id
            for row in owner.db.get_accessible_libraries(owner.owner_id, owner.organization_id)):
        raise ValueError('You already have a Library with this name. Import into it with --library ID.')


async def create_library(storage, identity, http, runtime):
    """Create the approved Library. A lost reply is safe: its name leads back to it."""
    from .import_delivery import refused
    with storage.lock():
        ticket = storage.get('reviews', identity)
        if not ticket.get('approved') or runtime.result_binding() != ticket['binding']:
            raise PermissionError('Import approval or Moodle connection changed')
        if (ticket.get('library_creation') or {}).get('library_id'):
            return True
        wanted = ticket['review']['destination']
        ticket['library_creation'] = {'status': 'not_confirmed', 'name': wanted['new_library'],
                                      'note': 'LAMB did not confirm the new Library. Continue this import to check it.'}
        storage.put('reviews', identity, ticket)
        library_id = await _own_library(http, wanted['new_library'], runtime.store.owner_id)
        if not library_id:
            try:
                created = await http.post('/creator/libraries', json={
                    'name': wanted['new_library'], 'description': wanted.get('description') or ''})
            except Exception as error:
                if not refused(error):
                    raise
                note = 'LAMB refused the new Library, so nothing was imported.'
                if getattr(error, 'status_code', None) == 409:
                    note += ' The name is taken in your organization. Start a new import with another name.'
                ticket['library_creation'].update(status='failed', note=note)
                storage.put('reviews', identity, ticket)
                return False
            library_id = created['id']
        ticket['library_creation'] = {'status': 'completed', 'name': wanted['new_library'], 'library_id': library_id}
        storage.put('reviews', identity, ticket)
        return True


async def _own_library(http, name, owner_id):
    listed = await http.get('/creator/libraries')
    return next((row['id'] for row in listed['libraries'] if row.get('name') == name and row.get('owner_user_id') == owner_id), None)


def bounded(rows, maximum=MAX_INVENTORY, label='entries'):
    if not isinstance(rows, (list, tuple)) or len(rows) > maximum:
        raise ValueError(f'Moodle inventory requires at most {maximum} {label}. Split the source into smaller groups.')
    return rows


def check_batch(children, max_documents, byte_limit):
    if not 1 <= len(children) <= max_documents:
        raise ValueError(f'Choose 1 to {max_documents} documents per import')
    if any(sum(child['review'][size] for child in children) > byte_limit for size in ('source_bytes', 'bytes')):
        raise ValueError(f'Documents exceed {byte_limit // 1024**2} MiB together. Select fewer files or narrow --path.')
