"""Deterministic tasks using the caller's LAMB-owned Moodle connection."""
import json
import shlex
from typing import Optional
import httpx
import typer
from lamb_cli.client import get_client

app = typer.Typer(no_args_is_help=True)


def run(tokens):
    # Read timeout covers the bounded server traversal. Connection/pool failures
    # still fail promptly. No workstation Moodle profile or token is inspected.
    with get_client(timeout=httpx.Timeout(120, connect=5, pool=5, write=10)) as client:
        result = client.post('/creator/moodle/tasks', json={'command': shlex.join(['moodle', *tokens])})
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@app.command()
def news(
    all_courses: bool = typer.Option(False, '--all-courses'),
    course: Optional[list[int]] = typer.Option(None, '--course', help='Repeat for several courses in one run.'),
    month: Optional[str] = typer.Option(None, '--month'),
    since: Optional[str] = typer.Option(None, '--since'),
    until: Optional[str] = typer.Option(None, '--until', help='Exclusive end date.'),
    tz: str = typer.Option('UTC', '--tz'),
    max_posts: int = typer.Option(200, '--max-posts', min=1, max=200, help="Matching posts per step."),
):
    """New forum posts in verified instructor courses, with coverage and evidence."""
    tokens = ['news', '--tz', tz, '--max-posts', str(max_posts)]
    if all_courses: tokens.append('--all-courses')
    for value in course or []: tokens += ['--course', str(value)]
    for key, value in [('month', month), ('since', since), ('until', until)]:
        if value is not None: tokens += ['--' + key, value]
    run(tokens)


@app.command()
def evidence(result_id: str, offset: int = typer.Option(0, '--offset', min=0)):
    """Read a bounded evidence page. Follow next_offset until null."""
    run(['evidence', result_id, '--offset', str(offset)])


forum_app = typer.Typer(no_args_is_help=True)
forum_app.command('activity')(news)
app.add_typer(forum_app, name='forum')


@app.command('continue')
def continue_run(result_id: str):
    """Continue a saved forum check; retrying the same result is idempotent."""
    run(['continue', result_id])


@app.command()
def runs():
    """List recovery handles for recent forum checks, including interrupted ones."""
    run(['runs'])


READ_TIMEOUT = 900  # a long document is read by the helper model in several calls


def document_run(tokens, session, confirm=None, read_timeout=180):
    with get_client(timeout=httpx.Timeout(read_timeout, connect=5, pool=5, write=10)) as client:
        result = client.post('/creator/moodle/documents/commands', json={
            'session': session, 'command': shlex.join(['moodle', *tokens]), 'confirm': confirm})
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


documents_app = typer.Typer(no_args_is_help=True)
app.add_typer(documents_app, name='documents')


@documents_app.command('start')
def documents_start():
    """Start an owned document session; pass its ID to listing/import commands."""
    with get_client() as client:
        result = client.post('/creator/moodle/documents/sessions')
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


document_groups = {}
for _kind in ('page', 'book', 'folder'):
    def make_listing(kind):
        def listing(course_id: int, session: str = typer.Option(..., '--session')):
            document_run([kind, 'list', str(course_id)], session)
        return listing
    group = typer.Typer(no_args_is_help=True)
    group.command('list')(make_listing(_kind))
    app.add_typer(group, name=_kind)
    document_groups[_kind] = group


course_app = typer.Typer(no_args_is_help=True)
app.add_typer(course_app, name='course')


@course_app.command('get')
def document_course(course_id: int, session: str = typer.Option(..., '--session')):
    """Select a verified instructor course before listing its files."""
    document_run(['course', 'get', str(course_id)], session)


@course_app.command('contents')
def document_contents(course_id: int, session: str = typer.Option(..., '--session')):
    """Inspect course modules and their file context IDs."""
    document_run(['course', 'contents', str(course_id)], session)


file_app = typer.Typer(no_args_is_help=True)
app.add_typer(file_app, name='file')


@file_app.command('list')
def document_files(contextid: int, component: str = typer.Option(..., '--component'),
                   filearea: str = typer.Option('content', '--filearea'),
                   filepath: str = typer.Option('/', '--filepath'),
                   itemid: int = typer.Option(0, '--itemid'),
                   session: str = typer.Option(..., '--session')):
    document_run(['file', 'list', str(contextid), '--component', component, '--filearea', filearea,
                  '--filepath', filepath, '--itemid', str(itemid)], session)


import_app = typer.Typer(no_args_is_help=True)
app.add_typer(import_app, name='import')


def folder_selection(kind, source_ref, path, exclude):
    tokens = [*kind, source_ref, '--path', path]
    for value in exclude: tokens += ['--exclude', value]
    return tokens


def destination_options(library, new_library=None, description=None):
    if bool(library) == bool(new_library):
        raise typer.BadParameter('Choose --library ID or --new-library NAME.')
    if library: return ['--library', library]
    return ['--new-library', new_library] + (['--description', description] if description is not None else [])


@document_groups['folder'].command('inspect')
def inspect_folder(source_ref: str, session: str = typer.Option(..., '--session'),
                   path: str = typer.Option('/', '--path'), exclude: list[str] = typer.Option([], '--exclude')):
    """Preview a recursive folder selection without downloading file contents."""
    document_run(folder_selection(['folder', 'inspect'], source_ref, path, exclude), session)


@import_app.command('folder')
def import_folder(source_ref: str, library: Optional[str] = typer.Option(None, '--library', help='ID of a Library you own.'),
                  new_library: Optional[str] = typer.Option(None, '--new-library', help='Create a Library with this name.'),
                  description: Optional[str] = typer.Option(None, '--description'),
                  session: str = typer.Option(..., '--session'), path: str = typer.Option('/', '--path'),
                  exclude: list[str] = typer.Option([], '--exclude'), confirm: Optional[str] = typer.Option(None, '--confirm')):
    """Review and import a folder tree to one Library. Confirm the returned review ID once."""
    document_run(folder_selection(['import', 'folder'], source_ref, path, exclude)
                 + destination_options(library, new_library, description), session, confirm)


@import_app.command('course')
def import_course(course_id: int, module: list[int] = typer.Option(..., '--module', help='Course module ID. Repeat for several.'),
                  library: Optional[str] = typer.Option(None, '--library', help='ID of a Library you own.'),
                  new_library: Optional[str] = typer.Option(None, '--new-library', help='Create a Library with this name.'),
                  description: Optional[str] = typer.Option(None, '--description'),
                  session: str = typer.Option(..., '--session'), confirm: Optional[str] = typer.Option(None, '--confirm')):
    """Review and import documents chosen across a course to one Library."""
    tokens = ['import', 'course', str(course_id)]
    for value in module: tokens += ['--module', str(value)]
    document_run(tokens + destination_options(library, new_library, description), session, confirm)


@document_groups['folder'].command('status')
def folder_status(batch_id: str, session: str = typer.Option(..., '--session')):
    document_run(['folder', 'status', batch_id], session)


@document_groups['folder'].command('retry')
def folder_retry(batch_id: str, session: str = typer.Option(..., '--session')):
    """Try again the approved files that failed."""
    document_run(['folder', 'retry', batch_id], session)


@document_groups['folder'].command('stop')
def folder_stop(batch_id: str, session: str = typer.Option(..., '--session')):
    """Stop the approved batch between files. Completed files stay available."""
    document_run(['folder', 'stop', batch_id], session)


@document_groups['folder'].command('finish')
def folder_finish(batch_id: str, session: str = typer.Option(..., '--session'), confirm: Optional[str] = typer.Option(None, '--confirm')):
    document_run(['folder', 'finish', batch_id], session, confirm)


for _kind in ('file', 'page', 'book'):
    def make_import(kind):
        def import_source(source_ref: str, library: str = typer.Option(..., '--library', help='ID of a Library you own.'),
                          session: str = typer.Option(..., '--session'),
                          confirm: Optional[str] = typer.Option(None, '--confirm', help='Review ID returned by the server.')):
            document_run(['import', kind, source_ref, '--library', library], session, confirm)
        return import_source
    import_app.command(_kind)(make_import(_kind))


@import_app.command('list')
def imports_list(session: str = typer.Option(..., '--session')):
    document_run(['import', 'list'], session)


@import_app.command('check')
def import_check(import_id: str, session: str = typer.Option(..., '--session'),
                 verify_content: bool = typer.Option(False, '--verify-content')):
    tokens = ['import', 'check', import_id]
    if verify_content: tokens += ['--verify-content']
    document_run(tokens, session)


@import_app.command('refresh')
def import_refresh(import_id: str, session: str = typer.Option(..., '--session'),
                   confirm: Optional[str] = typer.Option(None, '--confirm')):
    """Import the current version of a document. The earlier one stays in the Library."""
    document_run(['import', 'refresh', import_id], session, confirm)


@import_app.command('status')
def import_status(import_id: str, session: str = typer.Option(..., '--session')):
    """Show the current outcome and available actions for one import."""
    document_run(['import','status',import_id],session)


@import_app.command('finish')
def import_finish(import_id: str, session: str = typer.Option(..., '--session')):
    """Check whether the Library has converted an approved document."""
    document_run(['import', 'finish', import_id], session)


@file_app.command('read')
def file_read(source_ref: str, session: str = typer.Option(..., '--session')):
    """Read a listed file without importing it: helper-model overview and a READ_ID."""
    document_run(['file', 'read', source_ref], session, read_timeout=READ_TIMEOUT)


for _kind in ('page', 'book'):
    def make_read(kind):
        def read_document(source_ref: str, session: str = typer.Option(..., '--session')):
            document_run([kind, 'read', source_ref], session, read_timeout=READ_TIMEOUT)
        read_document.__doc__ = f'Read a listed Moodle {kind} without importing it.'
        return read_document
    document_groups[_kind].command('read')(make_read(_kind))


read_app = typer.Typer(help='Follow-ups on a document read with file/page/book read', no_args_is_help=True)
app.add_typer(read_app, name='read')


def selection_tokens(passages, pages):
    tokens = []
    if passages: tokens += ['--passages', passages]
    if pages: tokens += ['--pages', pages]
    return tokens


@read_app.command('summary')
def read_summary(read_id: str, session: str = typer.Option(..., '--session'),
                 passages: Optional[str] = typer.Option(None, '--passages'), pages: Optional[str] = typer.Option(None, '--pages'),
                 section: Optional[str] = typer.Option(None, '--section'), focus: Optional[str] = typer.Option(None, '--focus')):
    """Extended summary of part of the document by the helper model."""
    tokens = ['read', 'summary', read_id] + selection_tokens(passages, pages)
    if section: tokens += ['--section', section]
    if focus: tokens += ['--focus', focus]
    document_run(tokens, session, read_timeout=READ_TIMEOUT)


@read_app.command('ask')
def read_ask(read_id: str, question: str, session: str = typer.Option(..., '--session')):
    """Ask the helper model one question about the document."""
    document_run(['read', 'ask', read_id, question], session, read_timeout=READ_TIMEOUT)


@read_app.command('verbatim')
def read_verbatim(read_id: str, session: str = typer.Option(..., '--session'),
                  passages: Optional[str] = typer.Option(None, '--passages'), pages: Optional[str] = typer.Option(None, '--pages'),
                  find: Optional[str] = typer.Option(None, '--find'), offset: int = typer.Option(0, '--offset', min=0)):
    """Exact passages, paged."""
    tokens = ['read', 'verbatim', read_id] + selection_tokens(passages, pages)
    if find: tokens += ['--find', find]
    document_run(tokens + ['--offset', str(offset)], session)


chart_app = typer.Typer(help='Read-only chart pilot', no_args_is_help=True)
app.add_typer(chart_app, name='chart')

@chart_app.command('list')
def chart_list(offset: int = typer.Option(0, '--offset', min=0)):
    """List your authorized saved charts without collecting new data."""
    run(['chart', 'list', '--offset', str(offset)])

@chart_app.command('read')
def chart_read(chart_id: str):
    """Read the saved figures and timestamp, or a terminal deleted status."""
    run(['chart', 'read', chart_id])

@chart_app.command('submissions')
def chart_submissions(course: int = typer.Option(..., '--course', min=1),
                      tz: str = typer.Option('UTC', '--tz'),
                      language: str = typer.Option('en', '--language')):
    """Save a private assignment-submission chart and return its figures/handle."""
    run(['chart', 'submissions', '--course', str(course), '--tz', tz, '--language', language])
