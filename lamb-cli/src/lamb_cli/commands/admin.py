"""Scoped administrative discovery and proposals. Approval stays with the human."""
from __future__ import annotations

import json
import re
from typing import Optional
from urllib.parse import urljoin
import webbrowser

import typer

from lamb_cli.client import get_client
from lamb_cli.config import get_output_format, get_server_url
from lamb_cli.output import print_json, print_table, stdout_console

app = typer.Typer(help='Administrative menu, safe settings and human-reviewed proposals.', invoke_without_command=True)
settings_app = typer.Typer(help='Read settings or prepare a change for human review.')
changes_app = typer.Typer(help='Inspect administrative proposals and their execution status.')
app.add_typer(settings_app, name='settings')
app.add_typer(changes_app, name='changes')
ROOT = '/creator/admin/control'


def identifier(value, change=False):
    pattern = r'adm_[a-f0-9]{32}' if change else r'[a-z][a-z0-9-]{0,80}'
    if not re.fullmatch(pattern, value):
        raise typer.BadParameter('Use the identifier returned by the administrative menu or proposal')
    return value


def scope(mode, org):
    if mode not in {'admin', 'org-admin'}:
        raise typer.BadParameter('Choose admin or org-admin mode')
    return {'mode': mode, **({'org': org} if org else {})}


def public_url(path):
    if not isinstance(path, str) or not path.startswith(('/admin-review?', '/org-admin?', '/admin?')):
        raise typer.BadParameter('The server did not return a supported administrative form')
    return urljoin(get_server_url().rstrip('/') + '/', path.lstrip('/'))


def show_menu(data, output):
    if output == 'json':
        print_json(data)
        return
    organization = data.get('organization')
    name = organization['name'] if organization else 'Entire installation; choose --org for organization settings'
    stdout_console.print(f"Mode: {data['mode']}\nWorking in: {name}", markup=False)
    entries = [dict(item, action='Read / propose') for item in data['settings']]
    entries += [dict(item, action='Open human form') for item in data['human_forms']]
    print_table(entries, [('bundle', 'Area'), ('id', 'Name for commands'), ('label', 'Task'), ('action', 'Action')])
    stdout_console.print('\nRead: lamb admin settings show AREA --mode MODE --org SLUG\n'
                         'Propose: lamb admin settings propose AREA --changes JSON --mode MODE --org SLUG\n'
                         'Human form: lamb admin form NAME --mode MODE --org SLUG --open\n'
                         'Approval: open the exact proposal review in LAMB. No CLI approve or --yes bypass exists.', markup=False)


@app.callback()
def root(ctx: typer.Context):
    if ctx.invoked_subcommand is None:
        menu(mode='org-admin', org=None, output=None)


@app.command()
def menu(mode: str = typer.Option('org-admin', help='admin or org-admin.'),
         org: Optional[str] = typer.Option(None, help='Explicit organization slug.'),
         output: Optional[str] = typer.Option(None, '--output', '-o')):
    """List the operations available to the authenticated administrator."""
    with get_client() as client:
        data = client.get(ROOT + '/menu', params=scope(mode, org))
    show_menu(data, output or get_output_format())


@app.command()
def status(mode: str = typer.Option('org-admin'), org: Optional[str] = typer.Option(None)):
    """Show authenticated scope and the administrative approval boundary."""
    with get_client() as client:
        data = client.get(ROOT + '/menu', params=scope(mode, org))
    print_json({key: data[key] for key in ('mode', 'organization', 'approval', 'credentials')})


@app.command(name='read')
@settings_app.command(name='show')
def read_settings(area: str, mode: str = typer.Option('org-admin'), org: Optional[str] = typer.Option(None)):
    """Read specifically allowlisted settings; credentials are never returned."""
    with get_client() as client:
        data = client.get(ROOT + '/settings/' + identifier(area), params=scope(mode, org))
    print_json(data)


@app.command(name='propose')
@settings_app.command(name='propose')
def propose(area: str, changes: str = typer.Option(..., help='JSON object of documented nonsecret fields.'),
            mode: str = typer.Option('org-admin'), org: Optional[str] = typer.Option(None),
            open_review: bool = typer.Option(False, '--open', help='Open the human approval form.')):
    """Prepare exact before/after differences. This command never applies them."""
    try:
        values = json.loads(changes)
        if not isinstance(values, dict) or not values:
            raise ValueError()
    except (ValueError, TypeError):
        raise typer.BadParameter('Changes must be a nonempty JSON object of documented nonsecret fields') from None
    with get_client() as client:
        data = client.post(ROOT + '/proposals', json={'section': area, 'changes': values, **scope(mode, org)})
    data = dict(data, review_url=public_url(data['review_url']))
    print_json(data)
    if open_review:
        webbrowser.open(data['review_url'])


@app.command(name='change')
@changes_app.command(name='show')
@changes_app.command(name='status')
def change(change_id: str):
    """Inspect an owned proposal and its status; no approval token is returned."""
    with get_client() as client:
        data = client.get(ROOT + '/changes/' + identifier(change_id, change=True))
    print_json(data)


@app.command()
def form(name: str, mode: str = typer.Option('org-admin'), org: Optional[str] = typer.Option(None),
         open_form: bool = typer.Option(False, '--open', help='Open the authenticated human form.')):
    """Bring the human to the correct form without accepting credential arguments."""
    with get_client() as client:
        data = client.get(ROOT + '/forms/' + identifier(name), params=scope(mode, org))
    data = dict(data, url=public_url(data['url']))
    print_json(data)
    if open_form:
        webbrowser.open(data['url'])
