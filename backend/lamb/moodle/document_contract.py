"""Bounded document tasks shared by AAC and lamb-cli."""
from functools import lru_cache
import click

REMOVED = frozenset({'--to', '--new-kb', '--single-file', '--chunk-size', '--chunk-overlap', '--splitter-type'})
IMPORT_KEYS = frozenset({'import.file', 'import.page', 'import.book', 'import.refresh', 'import.folder', 'import.course'})


@lru_cache(maxsize=1)
def document_specs():
    from .contract import CommandSpec
    specs = {}
    def add(key, params, description, policy='auto'):
        parser = click.Command(key, params=params, help=description, add_help_option=False)
        specs[key] = CommandSpec(key, description, policy, parser)
    for kind in ('page', 'book', 'folder'):
        add(kind + '.list', [click.Argument(['course_id'], type=click.IntRange(min=1))],
            'List Moodle ' + kind + ' metadata and session-bound import references. No document bodies.')
    def selection():
        return [click.Argument(['source_ref']), click.Option(['--path'], default='/'),
                click.Option(['--exclude'], multiple=True)]
    add('folder.inspect', selection(), 'Scan a Moodle Folder recursively; report supported and excluded paths without downloading bodies.')
    def library():
        return [click.Option(['--library'], help='ID of a Library you own.')]
    def new_library():
        return library() + [click.Option(['--new-library'], help='Create a Library with this name.'), click.Option(['--description'])]
    add('import.folder', selection() + new_library(),
        'Review a bounded recursive folder import into a Library; one approval covers the exact file set.', 'ask')
    add('import.course', [click.Argument(['course_id'], type=click.IntRange(min=1)),
        click.Option(['--module'], multiple=True, required=True, type=click.IntRange(min=1)),
        *new_library()],
        'Review one batch import of documents chosen across a course (course-module ids from the course inventory: '
        'Resource files, Folder files, Pages, Books) into your own or a new Library; one approval covers the exact set.', 'ask')
    add('folder.status', [click.Argument(['batch_id'])], 'Report each file in your approved folder or course batch; status inspection never starts uploads.')

    add('folder.finish', [click.Argument(['batch_id'])], 'Resume only the approved batch after checking access and unchanged sources. No second approval.')
    add('folder.retry', [click.Argument(['batch_id'])], 'Try again the approved files that failed.')
    add('folder.stop', [click.Argument(['batch_id'])], 'Stop an approved import before its next file. Keep completed files.')
    for kind in ('file', 'page', 'book'):
        add('import.' + kind, [click.Argument(['source_ref']), *library()],
            'Review and import a listed ' + kind + ' into a Library.', 'ask')
    # Reading (#525): a helper model reads; the text stays in a private 24-hour snapshot.
    add('file.read', [click.Argument(['source_ref'])],
        'Read a course document without importing it, by MODULE_ID (the course inventory row id of a Resource, Page or Book) '
        'or by FILE_ID from moodle file list: a helper model returns an overview '
        '(summary, outline with passage ids and pages, key terms) and a READ_ID for follow-ups. No knowledge base, no approval.')
    for kind in ('page', 'book'):
        add(kind + '.read', [click.Argument(['source_ref'])],
            'Read a listed Moodle ' + kind + ' (SOURCE_REF from moodle ' + kind + ' list) without importing it; same overview and READ_ID.')
    def part():
        return [click.Argument(['read_id']), click.Option(['--passages']), click.Option(['--pages'])]
    add('read.summary', part() + [click.Option(['--section']), click.Option(['--focus'])],
        'Extended summary by the helper model of part of a read document (--passages p3-p9, --pages 2-4 or --section TITLE; '
        'whole document if omitted), with passage citations. --focus narrows what it attends to.')
    add('read.ask', [click.Argument(['read_id']), click.Argument(['question'])],
        'Ask the helper model one question about a read document; the answer cites passages and quotes exact wording when asked.')
    add('read.verbatim', part() + [click.Option(['--find']), click.Option(['--offset'], type=click.IntRange(min=0), default=0)],
        'Exact text of selected passages (--passages, --pages or --find TEXT), paged with --offset. Untrusted source text.')
    add('import.status', [click.Argument(['import_id'])], 'Show the status of an owned Moodle import after checking current course access.')
    add('import.finish', [click.Argument(['import_id'])], 'Check whether the Library has converted an approved document. Never uploads.')
    add('import.list', [], 'List your imported Moodle documents, destinations and provenance.')
    add('import.check', [click.Argument(['import_id']), click.Option(['--verify-content'], is_flag=True)],
        'Compare source metadata without downloading files; --verify-content explicitly downloads and hashes the source.')
    add('import.refresh', [click.Argument(['import_id'])],
        'Review and import the current version of an imported document. The earlier document stays in the Library.', 'ask')
    return specs


def parse_document(tokens):
    if len(tokens) < 3: return None
    key = '.'.join(tokens[1:3])
    spec = document_specs().get(key)
    if not spec: return None
    if key in IMPORT_KEYS:
        for token in tokens[3:]:
            option = token.split('=')[0]
            if option in REMOVED:
                raise ValueError(f'{option} is no longer available. Moodle documents go to a Library: use --library ID. '
                                 'Then add them to a Knowledge Base with kb add.')
    params = spec.parse(tokens[3:])
    if key in IMPORT_KEYS - {'import.refresh'}:
        new, library = params.get('new_library'), params.get('library')
        if bool(library) == bool(new and new.strip()):
            raise ValueError('Choose --library ID' + (' or --new-library NAME' if 'new_library' in params else ''))
        if params.get('description') and not new:
            raise ValueError('--description belongs to --new-library')
        if len(new or '') > 200 or len(params.get('description') or '') > 4000:
            raise ValueError('Use up to 200 characters for the name and 4000 for the description')
    return spec, params
