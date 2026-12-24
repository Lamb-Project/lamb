"""Resume the approved subset, without replaying a folder or resetting completed jobs."""
from .batch_status import status
from .document_sources import activity_sources, modules
from .forum_activity import transient_failure
from .imports import ResumeImport, prepared_source, store_for_runtime
from .workload import bounded, require_destination


def _current(client, record, module, source):
    from .course_batch import resource_files
    from .folders import clean_path, folder_files

    kind, course, path = source['kind'], source['course_id'], source['source_path']
    expected_type = {'folder_file':'folder', 'course_file':'resource'}.get(kind, kind)
    if (not module or module.get('modname') != expected_type
            or module.get('uservisible') is False or module.get('visible') == 0
            or int(module.get('instance', 0)) != source['item_id']):
        raise PermissionError('Missing source')
    base, owner = record['base_url'], record['moodle_user_id']
    if kind in {'book','page'}:
        found = activity_sources(client, kind, course, owner, base,
                                 selected=source['item_id'], verified_module=module)
        if len(found) != 1:
            raise PermissionError('Ambiguous activity')
        return dict(found[0][0], source_path=module.get('name', '')[:1000])
    # Select only the original file. Malformed or new siblings cannot enter this approval.
    candidates = []
    for entry in bounded(module.get('contents', [])):
        if not isinstance(entry, dict) or entry.get('type') != 'file':
            continue
        if entry.get('filename') != source['file']['filename']:
            continue
        if kind == 'folder_file':
            try:
                current = clean_path(entry.get('filepath', '/'), True) + entry['filename']
            except ValueError:
                continue
            if current != path:
                continue
        candidates.append(entry)
    if len(candidates) != 1:
        raise PermissionError('Ambiguous document')
    module = dict(module, contents=candidates)
    if kind == 'folder_file':
        fresh = folder_files(client, base, owner, source, module=module)[1]
    elif kind == 'course_file':
        fresh = resource_files(module, course, base)
    else:
        raise ValueError('Unsupported batch document')
    if len(fresh) != 1 or fresh[0]['source_path'] != path or fresh[0].get('external'):
        raise PermissionError('Source no longer importable')
    return fresh[0]


def prepare_remaining(runtime, client, record, token, ticket, *, retry=False):
    """Caller checked the owner, Moodle account, current teaching role and confirmation."""
    from .folders import PreparedFolder

    storage = store_for_runtime(runtime)
    current = status(runtime, ticket)
    require_destination(runtime, current['destination'])
    binding = runtime.result_binding()
    course = ticket['review']['source']['course_id']
    def selected(row):
        return row.get('can_retry') if retry else row['status'] in {'not_started', 'retryable'}
    catalog = {}
    if any(selected(row) for row in current['files']):
        for module in modules(client, course):
            mid = module.get('id')
            if type(mid) is int or (isinstance(mid, str) and mid.isdecimal()):
                key = int(mid)
                catalog[key] = None if key in catalog else module
    children, blocked = [], {}
    for identity, row in zip(ticket['children'], current['files']):
        if not retry and row['status'] in {'processing','replacement_ready'}:
            children.append(ResumeImport(storage.get('receipts', row['import_id']), storage))
            continue
        if not selected(row):
            continue
        stage = 'source_changed'
        try:
            child = storage.get('reviews', identity)
            old = child['source']
            if int(old['course_id']) != int(course):
                raise PermissionError('Wrong source course')
            fresh = _current(client, record, catalog.get(old['module_id']), old)
            if fresh['metadata_hash'] != old['metadata_hash']:
                raise PermissionError('Source metadata changed')
            stage = 'conversion_failed'
            data = prepared_source(runtime, record, token, child['key'], ticket['params'],
                                   fresh, None, ticket['review']['destination'])
            expected = {k:v for k,v in child['review'].items() if k not in {'review_id','expires_at'}}
            if data['review'] != expected:
                blocked[identity] = 'source_changed'
                continue
            data['review'] = child['review']
            if retry:
                data['retry_failure_id'] = row['import_id']
            children.append(data)
        except (KeyError, TypeError, IndexError, AttributeError, ValueError, OSError) as exc:
            blocked[identity] = 'retryable' if transient_failure(exc) else stage
    return PreparedFolder(ticket, children, storage, binding, blocked)
