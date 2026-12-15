"""Live instructor-scoped source resolution. Document bodies stay server-side."""
import hashlib
import json
from pathlib import PurePosixPath
from moodle_cli.services.course import CourseContent, CourseService
from .scope import MoodleScope
from .documents import Download, download_file, session_scope, MAX_BYTES
from .html_document import convert_html
from .workload import MAX_INVENTORY, bounded


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(value).hexdigest()


def modules(client, course, *, locations=None):
    result = []
    # Inspect the raw list before constructing all the course models.
    sections = CourseService(client).call('core_course_get_contents', courseid=course)
    for section in bounded(sections, label='sections'):
        if not isinstance(section, dict):
            raise ValueError('Malformed Moodle section. Inspect the course inventory.')
        children = bounded(section.get('modules', []), label='modules')
        if len(result) + len(children) > MAX_INVENTORY:
            raise ValueError(f'Course exceeds {MAX_INVENTORY} modules. Split the course before importing.')
        result.extend(CourseContent(**section).modules)
    if locations is not None:
        # Use the same bounded section response as the source checks. Keep
        # presentation metadata out of durable file identities and provenance.
        from .course_structure import with_subsection_links
        for section in with_subsection_links(list(sections)):
            parent = (section.get("subsection_of") or {}).get("section_name")
            for module in section.get("modules", []):
                locations[int(module["id"])] = {
                    "parent": str(parent or "")[:255],
                    "section": str(section.get("name") or "")[:255],
                    "module": str(module.get("name") or "")[:255],
                }
    return result


def book_chapters(module):
    entries = bounded(module.get('contents', []))
    structure = next((e for e in entries if e.get('filename') == 'structure' and e.get('type') == 'content'), None)
    if not structure:
        raise ValueError('Moodle did not provide this book’s chapter structure')
    if not isinstance(structure.get('content'), str) or len(structure['content']) > 1024**2:
        raise ValueError('Moodle book structure exceeds the inventory limit')
    try:
        tree = json.loads(structure['content'])
    except (ValueError, RecursionError):
        raise ValueError('Moodle book structure is invalid or too deeply nested') from None
    by_path = {e.get('filepath'): e for e in entries if e.get('filename') == 'index.html'}
    visible, hidden = [], 0
    def walk(nodes, parent_hidden=False, depth=0):
        nonlocal hidden
        if depth > 32:
            raise ValueError('Book nesting exceeds 32 levels. Split the book into smaller sections.')
        for node in bounded(nodes):
            if hidden + len(visible) >= MAX_INVENTORY:
                raise ValueError('Moodle book has too many chapters. Split the book before importing.')
            is_hidden = parent_hidden or bool(int(node.get('hidden', 0)))
            if is_hidden:
                hidden += 1
            else:
                href = node['href'].strip('/')
                path = '/' + href.rsplit('/', 1)[0] + '/'
                if len(visible) >= 100:
                    raise ValueError('Book import is limited to 100 visible chapters')
                file = by_path.get(path)
                if not file: raise ValueError('Moodle chapter export is incomplete; nothing imported')
                visible.append({'title': node['title'], 'level': int(node.get('level', 0)),
                    'chapter_id': int(path.strip('/')), 'url': file['fileurl'], 'filename': 'index.html',
                    'filesize': file.get('filesize', 0), 'timemodified': file.get('timemodified', 0)})
            walk(node.get('subitems', []), is_hidden, depth + 1)
    walk(tree)
    if sum(int(item['filesize'] or 0) for item in visible) > MAX_BYTES:
        raise ValueError('Combined book exceeds the 10 MiB import limit')
    return visible, hidden


def activity_sources(client, kind, course, owner_moodle_id, base_url, selected=None, *, verified_module=None):
    if verified_module is None:
        course = MoodleScope(client, owner_moodle_id).require_teacher(course)
    result = []
    for module in ([verified_module] if verified_module is not None else modules(client, course)):
        if module.get('modname') != kind: continue
        if module.get('uservisible') is False or module.get('visible') == 0: continue
        if selected is not None and int(module['instance']) != selected: continue
        proof = {'kind': kind, 'course_id': course, 'module_id': int(module['id']),
            'item_id': int(module['instance']), 'title': str(module.get('name', ''))[:1000],
            'source_url': base_url.rstrip('/') + '/mod/' + kind + '/view.php?id=' + str(module['id'])}
        entries = bounded(module.get('contents', []))
        if kind == 'page':
            # Moodle exports an index.html plugin-file URL. Listing never needs
            # mod_page_get_pages_by_courses (which returns every Page body).
            entry = next((e for e in entries if e.get('filename') == 'index.html' and e.get('filepath', '/') == '/'), {})
            proof.update(timemodified=entry.get('timemodified'), size_bytes=entry.get('filesize') or None,
                         size_is_estimate=True)
            if entry.get('fileurl'):
                proof['file'] = {'filename': 'index.html', 'url': entry['fileurl'], 'filesize': entry.get('filesize') or 0}
            elif selected is not None:
                raise ValueError('Moodle did not export this Page as an importable file')
        else:
            proof.update(timemodified=max((e.get('timemodified') or 0 for e in entries), default=0),
                         size_bytes=sum(e.get('filesize') or 0 for e in entries), size_is_estimate=True)
            # A malformed/large Book must not block other items in the listing.
            if selected is not None:
                chapters, hidden = book_chapters(module)
                proof.update(chapters=chapters, hidden_chapters_skipped=hidden)
        proof['metadata_hash'] = digest(proof)
        result.append((proof, None))
    return result


def public_source(proof):
    return {k: v for k, v in proof.items() if k not in {'chapters', 'listing', 'file', 'metadata_hash'}}


def list_activities(client, kind, course, owner_moodle_id, base_url, context):
    rows = activity_sources(client, kind, course, owner_moodle_id, base_url)
    context['course_id'] = int(course)
    output = []
    for proof, _ in rows:
        ref = 'md_' + digest([session_scope(context), kind, course, proof['item_id']])[:24]
        context.setdefault('documents', {})[ref] = proof
        output.append(dict(public_source(proof), source_ref=ref))
    return output


def resolve_source(client, base_url, owner_moodle_id, context, kind, ref=None, saved=None):
    proof = saved or (context.get('files', {}).get(ref) if kind == 'file' else context.get('documents', {}).get(ref))
    if not proof or (not saved and proof['course_id'] != context.get('course_id')):
        raise PermissionError('List this source in the selected instructor course and this conversation before importing')
    if proof.get('kind', 'file') != kind:
        raise PermissionError('Source reference has a different document type; list the requested source')
    course = MoodleScope(client, owner_moodle_id).require_teacher(proof['course_id'])
    if kind == 'course_file':
        from .course_batch import resource_files
        module = next((m for m in modules(client, course) if int(m['id']) == proof['module_id']
                       and m.get('modname') == 'resource'), None)
        found = next((f for f in resource_files(module, course, base_url)
                      if f['source_path'] == proof['source_path']), None) if module else None
        if not found or module.get('uservisible') is False or module.get('visible') == 0:
            raise PermissionError('Moodle resource file disappeared or is no longer accessible')
        return found, None
    if kind == 'folder_file':
        from .folders import folder_files
        _, files = folder_files(client, base_url, owner_moodle_id, proof)
        found = next((f for f in files if f['source_path'] == proof['source_path']), None)
        if not found: raise PermissionError('Moodle folder file disappeared or is no longer accessible')
        return found, None
    if kind == 'file':
        from .scoped_reads import execute_scoped_read
        fresh_context = dict(context, course_id=course)
        files = execute_scoped_read(client, 'file.list', proof['listing'], owner_moodle_id=owner_moodle_id, context=fresh_context)
        item = next((f for f in files if f.get('url') == proof['file']['url'] and f.get('filename') == proof['file']['filename']), None)
        if not item: raise PermissionError('Moodle source disappeared or is no longer accessible')
        module = next((m for m in modules(client, course) if m.get('contextid') == proof['listing']['contextid']), None)
        if not module: raise PermissionError('Moodle source is outside the verified course')
        clean = {k: v for k, v in item.items() if k != 'file_id'}
        current = {'kind': 'file', 'course_id': course, 'listing': proof['listing'], 'file': item,
            'module_id': module['id'], 'item_id': module.get('instance'), 'title': item['filename'],
            'timemodified': item.get('timemodified', 0), 'size_bytes': item.get('filesize', 0),
            'source_url': base_url.rstrip('/') + '/mod/' + module['modname'] + '/view.php?id=' + str(module['id']),
            'metadata_hash': digest(clean)}
        return current, None
    candidates = activity_sources(client, kind, course, owner_moodle_id, base_url, selected=proof['item_id'])
    found = next((row for row in candidates if row[0]['item_id'] == proof['item_id']), None)
    if not found: raise PermissionError('Moodle source disappeared or is no longer accessible')
    return found


def materialize(proof, raw, base_url, token, single_file):
    """Return a download, private originals and losses; never return these to AAC."""
    kind = proof['kind']
    originals, losses = {}, {}
    if kind in {'file', 'folder_file', 'course_file'}:
        download = download_file(base_url, token, proof['file'], single_file=single_file)
        originals[download.filename] = download.content
        if PurePosixPath(download.filename).suffix.lower() == '.html':
            text, losses = convert_html(download.content.decode('utf-8'), proof['source_url'])
            download = Download(PurePosixPath(download.filename).stem + '.md', text.encode(), 'text/markdown')
        if kind in {'folder_file', 'course_file'}:
            # Preserve stable, distinct destination names for duplicate basenames.
            path = PurePosixPath(download.filename)
            name = path.stem[:120] + '-' + digest([proof['module_id'], proof['source_path']])[:12] + path.suffix
            download = Download(name, download.content, download.content_type)
    elif kind == 'page':
        if raw is None:
            raw = download_file(base_url, token, proof['file'], single_file=True).content.decode('utf-8')
        originals['original.html'] = raw.encode()
        if len(originals['original.html']) > MAX_BYTES:
            raise ValueError('Page source exceeds the 10 MiB import limit')
        text, losses = convert_html(raw, proof['source_url'])
        download = Download('page-' + str(proof['item_id']) + '.md', text.encode(), 'text/markdown')
    else:
        parts = ['# ' + proof['title']]
        converted = len(parts[0].encode())
        for chapter in proof['chapters']:
            source = download_file(base_url, token, chapter, single_file=True)
            originals[str(chapter['chapter_id']) + '.html'] = source.content
            if sum(map(len, originals.values())) > MAX_BYTES:
                raise ValueError('Combined book exceeds the 10 MiB import limit')
            text, dropped = convert_html(source.content.decode('utf-8'), proof['source_url'])
            for key, n in dropped.items(): losses[key] = losses.get(key, 0) + n
            parts.append('#' * min(6, chapter['level'] + 2) + ' ' + chapter['title'] + '\n\n' + text)
            converted += len(parts[-1].encode()) + 2
            if converted > MAX_BYTES:
                raise ValueError('Converted book exceeds the 10 MiB limit')
        if not proof['chapters']: raise ValueError('Book has no visible chapters to import')
        download = Download('book-' + str(proof['item_id']) + '.md', '\n\n'.join(parts).encode(), 'text/markdown')
    if len(download.content) > MAX_BYTES: raise ValueError('Converted document exceeds the 10 MiB limit')
    return download, originals, losses
