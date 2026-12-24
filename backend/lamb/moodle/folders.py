"""Deterministic, bounded Moodle Folder inventory and approved batch imports."""
from dataclasses import dataclass
from pathlib import PurePosixPath
import time
import asyncio
from .document_sources import digest, modules
from .documents import KB_TYPES, MAX_BYTES, session_scope, Download
from .scope import MoodleScope
from .imports import PreparedImport, ResumeImport, prepared_source, store_for_runtime, same_import_account
from .batch_status import status
from .import_store import ImportStore
from .workload import bounded, check_batch, require_destination

MAX_FILES = 20
MAX_ENTRIES = 100
MAX_BATCH_BYTES = 20 * 1024 * 1024


def clean_path(path, directory=False):
    if not isinstance(path, str) or not path.startswith('/') or '\\' in path or any(c in path for c in '\r\n\x00'):
        raise ValueError('Use an absolute Moodle folder path, for example /readings/')
    if len(path) > 2048 or path.count('/') > 64:
        raise ValueError('Moodle folder paths must fit 2048 characters and 64 levels')
    if any(part in {'.', '..'} for part in path.split('/')):
        raise ValueError('Moodle folder paths cannot contain traversal components')
    normalized = '/' + '/'.join(part for part in path.split('/') if part)
    return normalized.rstrip('/') + '/' if directory else normalized


def folder_modules(client, course, owner):
    MoodleScope(client, owner).require_teacher(course)
    return [m for m in modules(client, course) if m.get('modname') == 'folder'
            and m.get('uservisible') is not False and m.get('visible') != 0]


def folder_source(module, course, base_url):
    return {'kind': 'folder', 'course_id': int(course), 'module_id': int(module['id']),
            'item_id': int(module['instance']), 'title': str(module.get('name', 'Folder'))[:1000],
            'source_url': base_url.rstrip('/') + '/mod/folder/view.php?id=' + str(module['id'])}


def listing(client, record, context, course):
    result = []
    for module in folder_modules(client, course, record['moodle_user_id']):
        source = folder_source(module, course, record['base_url'])
        ref = 'mfld_' + digest([session_scope(context), course, module['id']])[:24]
        context.setdefault('folders', {})[ref] = source
        result.append(dict(source, source_ref=ref,
                           file_count=sum(e.get('type') == 'file' for e in bounded(module.get('contents', [])))))
    context['course_id'] = int(course)
    return result


def folder_files(client, base_url, owner, proof, *, selection='/', module=None):
    module = module or next((m for m in folder_modules(client, proof['course_id'], owner)
                   if int(m['id']) == proof['module_id'] and int(m['instance']) == proof['item_id']), None)
    if not module: raise PermissionError('Moodle Folder is no longer accessible in this instructor course')
    source = folder_source(module, proof['course_id'], base_url)
    result, paths = [], set()
    exact = proof.get('source_path') if proof.get('kind') == 'folder_file' else None
    for entry in bounded(module.get('contents', [])):
        if not isinstance(entry, dict):
            raise ValueError('Malformed Moodle Folder entry. Inspect the source before importing.')
        if entry.get('type') != 'file': continue
        name = entry.get('filename', '')
        if not isinstance(name, str) or not name or len(name) > 255 or PurePosixPath(name).name != name or '\\' in name:
            raise ValueError('Invalid Moodle Folder filename')
        path = clean_path(entry.get('filepath', '/'), True) + name
        path = clean_path(path)
        if not path.startswith(selection) or (exact is not None and path != exact):
            continue
        if len(result) >= MAX_ENTRIES:
            raise ValueError(f'Folder inventory exceeds {MAX_ENTRIES} files. Select a smaller --path.')
        if path in paths: raise ValueError('Moodle returned duplicate folder paths; import withheld')
        paths.add(path)
        file = {'filename': name, 'url': entry.get('fileurl', ''),
                'filesize': max(0, int(entry.get('filesize', 0))), 'timemodified': entry.get('timemodified', 0)}
        current = {**source, 'kind': 'folder_file', 'title': path, 'source_path': path,
                   'file': file, 'timemodified': file['timemodified'], 'size_bytes': file['filesize'],
                   'external': bool(entry.get('isexternalfile', False))}
        current['metadata_hash'] = digest(current)
        result.append(current)
    return source, sorted(result, key=lambda row: row['source_path'])


def inventory(runtime, client, record, params, saved=None):
    proof = saved or runtime.context.get('folders', {}).get(params['source_ref'])
    if not proof or (not saved and proof['course_id'] != runtime.context.get('course_id')):
        raise PermissionError('List this Moodle Folder in this conversation and selected instructor course first')
    path = clean_path(params.get('path', '/'), True)
    excluded = {clean_path(p, p.endswith('/')) for p in bounded(params.get('exclude', []), MAX_ENTRIES, 'exclusions')}
    source, files = folder_files(client, record['base_url'], record['moodle_user_id'], proof, selection=path)
    if not files: raise ValueError('No files found beneath this Moodle folder path')
    if any(not any(f['source_path'] == p or (p.endswith('/') and f['source_path'].startswith(p)) for f in files)
           for p in excluded):
        raise ValueError('An excluded path was not present in this folder selection; inspect again')
    included, skipped = [], []
    for file in files:
        p = file['source_path']
        reason = ('excluded_by_user' if any(p == x or (x.endswith('/') and p.startswith(x)) for x in excluded) else
                  'external_repository_file' if file['external'] else
                  'unsupported_format' if PurePosixPath(p).suffix.lower() not in KB_TYPES else
                  'over_10_MiB' if file['size_bytes'] > MAX_BYTES else None)
        if reason: skipped.append({'path': p, 'bytes': file['size_bytes'], 'reason': reason})
        else: included.append(file)
    result = {'source': source, 'path': path, 'files': [{'path': f['source_path'], 'bytes': f['size_bytes']} for f in included],
              'skipped': skipped, 'file_count': len(included), 'source_bytes': sum(f['size_bytes'] for f in included),
              'limits': {'files_per_batch': MAX_FILES, 'bytes_per_batch': MAX_BATCH_BYTES}}
    result['ready'] = bool(included) and len(included) <= MAX_FILES and result['source_bytes'] <= MAX_BATCH_BYTES
    return result, included


def build(runtime, client, record, token, params, saved=None):
    require_destination(runtime, params)
    inv, sources = inventory(runtime, client, record, params, saved)
    if not inv['ready']:
        raise ValueError('Choose 1-20 supported files totalling at most 20 MiB; narrow --path or use --exclude')
    destination = {'single_file': False, 'kb_id': params['kb_id']}
    if params.get('new_kb'):
        destination.update(new_kb=params['new_kb'], description=params.get('description', ''))
    children = []
    for source in sources:
        child = prepared_source(runtime, record, token, 'import.folder-file', params, source, None, destination)
        children.append(child)
        workload = check_batch(children, MAX_FILES, MAX_BATCH_BYTES)
    review = {**inv, 'kind': 'folder', 'workload': workload, 'destination': destination,
              'bytes': sum(c['review']['bytes'] for c in children),
              'files': [dict(c['review'], path=c['source']['source_path']) for c in children],
              'conversion_notice': children[0]['review']['conversion_notice'],
              'note': 'One approval covers these exact files. Unsupported and excluded files are not imported. No silent synchronization.'}
    return review, children


def prepare_folder(runtime, client, record, token, params):
    review, children = build(runtime, client, record, token, params)
    storage = store_for_runtime(runtime)
    child_ids = [storage.review(c)['review_id'] for c in children]
    return storage.review({'review': review, 'scope': session_scope(runtime.context), 'binding': runtime.result_binding(),
                           'key': 'import.folder', 'params': dict(params, exclude=list(params['exclude'])),
                           'children': child_ids})


@dataclass
class PreparedFolder:
    ticket: dict
    children: list
    store: ImportStore
    resume_binding: dict | None = None
    blocked: dict | None = None


def confirm_folder(runtime, client, record, token, params, review):
    if not review: raise PermissionError('Inspect and approve the exact folder inventory first')
    storage = store_for_runtime(runtime)
    ticket = storage.get('reviews', review.get('review_id'))
    if (ticket['scope'] != session_scope(runtime.context) or ticket['binding'] != runtime.result_binding()
            or ticket['key'] != 'import.folder' or ticket['review'] != review):
        raise PermissionError('Folder approval belongs to another owner, session or connection')
    if ticket['params'] != dict(params, exclude=list(params['exclude'])):
        raise PermissionError('Folder selection changed after review')
    if not ticket.get('approved') and review['expires_at'] < time.time():
        raise PermissionError('Folder review expired; inspect it again')
    fresh, children = build(runtime, client, record, token, params)
    for old, current in zip(review.get('files', []), fresh.get('files', [])):
        if 'ingestion' not in old:
            current.pop('ingestion', None)
    if fresh != {k:v for k,v in review.items() if k not in {'review_id','expires_at'}}:
        raise PermissionError('Folder contents changed after review; no further files imported. Review again.')
    for child, key in zip(children, ticket['children']):
        child['review'] = storage.get('reviews', key)['review']
    return PreparedFolder(ticket, children, storage)


async def deliver_folder(prepared, http, runtime, owner, emit=None):
    """Keep the original signed-in client alive across a browser disconnect."""
    from .batch_worker import run_batch
    return await run_batch(prepared, http, runtime, owner, emit)


async def transfer(prepared, http, runtime, owner, emit, stopped):
    from .import_delivery import deliver
    storage, ticket = prepared.store, prepared.ticket
    identity = ticket['review']['review_id']
    with storage.lock():
        ticket = storage.get('reviews', identity)
        if ticket['review'] != prepared.ticket['review']:
            raise PermissionError('Batch review changed before delivery')
        if prepared.resume_binding is not None:
            if not ticket.get('approved') or not same_import_account(ticket['binding'], prepared.resume_binding):
                raise PermissionError('Unknown batch for this Moodle account')
            ticket['binding'] = prepared.resume_binding
        if runtime.result_binding() != ticket['binding']:
            raise PermissionError('Moodle connection changed before folder delivery')
        require_destination(runtime, ticket['review']['destination'])
        ticket['approved'] = True
        ticket.setdefault('blocked', {}).update(prepared.blocked or {})
        storage.put('reviews', identity, ticket)
    if not prepared.children:
        return status(runtime, ticket)
    if ticket['review']['destination'].get('new_kb'):
        from .folder_destination import create_destination
        try:
            created = await create_destination(storage, identity, http, runtime)
        except Exception:
            latest = storage.get('reviews', identity)
            if not latest.get('kb_creation') or runtime.result_binding() != latest['binding']:
                raise
            return status(runtime, latest)
        if not created:
            return status(runtime, storage.get('reviews', identity))
        ticket = storage.get('reviews', identity)
    from .course_history import CourseHistory, UnverifiedPriorImport
    history = CourseHistory() if ticket['key'] == 'import.course' and not ticket.get('kb_creation') else None
    scope = dict(ticket['binding'], course_id=ticket['review']['source']['course_id'])
    total = len(ticket['children'])
    for child in prepared.children:
        if stopped():
            break
        if runtime.result_binding() != ticket['binding']:
            raise PermissionError('Moodle connection changed. Inspect batch status.')
        await asyncio.to_thread(runtime.validate_result_binding, scope, 'moodle.folder.status')
        if stopped():
            break
        if isinstance(child, ResumeImport):
            delivery = child
            review_id = child.receipt['review']['review_id']
        else:
            if ticket.get('kb_creation'):
                # The review stays immutable. Receipts bind the actual created id.
                child = dict(child, destination={'single_file': False, 'kb_id': ticket['kb_creation']['kb_id']})
            download = Download(child['filename'], storage.decode(child['content']), child['content_type'])
            delivery = PreparedImport(download, child, storage)
            review_id = child['review']['review_id']
        if review_id not in ticket['children']:
            raise PermissionError('This file was not part of the approved list')
        if emit:
            await emit({'status': 'moodle_batch', 'batch_id': identity,
                        'current': ticket['children'].index(review_id) + 1, 'total': total})
        if stopped():
            break
        try:
            await deliver(delivery, http, runtime, owner, course_history=history)
        except Exception as error:
            # Receipts distinguish an unstarted file from an uncertain upload.
            # Do not claim that an HTTP error means the remote write failed.
            with storage.lock():
                ticket = storage.get('reviews', identity)
                ticket.setdefault('blocked', {})[review_id] = (
                    'prior_unverified' if isinstance(error, UnverifiedPriorImport) else 'retryable')
                try:
                    storage.put('reviews', identity, ticket)
                except ValueError:
                    # Even at full quota, the durable child receipt governs whether a retry is safe.
                    break
    return status(runtime, storage.get('reviews', identity))
