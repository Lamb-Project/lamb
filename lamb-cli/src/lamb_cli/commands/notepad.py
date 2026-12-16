"""Creator Notepads for conversation-start prompts."""
from contextlib import contextmanager
from typing import Optional

import typer

from lamb_cli.client import get_client
from lamb_cli.config import get_output_format
from lamb_cli.notepads import ROOT, append, pages, path, receipt
from lamb_cli.output import format_output

app = typer.Typer(help="Manage numbered Notepad pages for assistant prompts.")
COLUMNS = [("id", "ID"), ("name", "Name"), ("page_count", "Pages"), ("revision", "Revision"),
           ("owner_name", "Owner"), ("is_shared", "Shared")]


@contextmanager
def inputs():
    try:
        yield
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


def show(data, output):
    fields = COLUMNS + ([("page", "Selected page")] if "page" in data else [("titles", "Page titles")])
    format_output(data, fields, output or get_output_format())


@app.command("list")
def list_books(
    search: str = typer.Option("", "--search", help="Filter names by text."),
    page: int = typer.Option(1, "--page", min=1, help="Results page."),
    per_page: int = typer.Option(20, "--per-page", min=1, max=100, help="Results per page."),
    output: str = typer.Option(None, "-o", "--output", help="table, json or plain"),
) -> None:
    """List your Notepads and those shared in the organization."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(ROOT, params={"search": search, "page": page, "per_page": per_page})
    format_output(data if fmt == "json" else data["items"], COLUMNS, fmt)


@app.command("get")
def get_book(
    notepad_id: str = typer.Argument(..., help="ID from notepad list."),
    page: Optional[int] = typer.Option(None, "--page", min=1, help="Show the text of one numbered page."),
    output: str = typer.Option(None, "-o", "--output", help="table, json or plain"),
) -> None:
    """Show revision and titles, or one complete page."""
    with inputs(), get_client() as client:
        data = receipt(client.get(path(notepad_id)), page)
    show(data, output)


@app.command("create")
def create_book(
    name: str = typer.Argument(..., help="Notepad name."),
    initial: Optional[str] = typer.Option(None, "--pages", help="JSON array of objects with title and text."),
    output: str = typer.Option(None, "-o", "--output", help="table, json or plain"),
) -> None:
    """Create a private Notepad with optional pages in order."""
    with inputs(), get_client() as client:
        data = receipt(client.post(ROOT, json={"name": name, "pages": pages(initial)}))
    show(data, output)


@app.command("add-page")
def add_page(
    notepad_id: str = typer.Argument(..., help="ID from notepad list."),
    revision: int = typer.Option(..., "--revision", min=1, help="Revision from notepad get."),
    title: str = typer.Option(..., "--title", help="Distinct page title."),
    text: str = typer.Option(..., "--text", help="Content to insert into the system prompt."),
    output: str = typer.Option(None, "-o", "--output", help="table, json or plain"),
) -> None:
    """Append one page if the teacher's copy is still current."""
    with inputs(), get_client() as client:
        endpoint = path(notepad_id)
        document = append(client.get(endpoint), revision, title, text)
        data = receipt(client.put(endpoint, json=document))
    show(data, output)
