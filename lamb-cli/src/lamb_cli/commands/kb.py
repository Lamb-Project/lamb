"""Knowledge base management commands — lamb kb *."""

from __future__ import annotations

import time
from typing import Optional

import typer

from lamb_cli import moves
from lamb_cli.client import get_client
from lamb_cli.config import get_output_format
from lamb_cli.output import format_output, print_error, print_success

app = typer.Typer(help="Manage knowledge bases.")

KB_LIST_COLUMNS = [
    ("id", "ID"),
    ("name", "Name"),
    ("description", "Description"),
    ("is_owner", "Owner"),
    ("is_shared", "Shared"),
    ("legacy", "Old KB Server"),
]

KB_DETAIL_FIELDS = [
    ("id", "ID"),
    ("name", "Name"),
    ("description", "Description"),
    ("is_owner", "Owner"),
    ("is_shared", "Shared"),
    ("can_modify", "Can Modify"),
    ("legacy", "Old KB Server"),
    ("documents", "Documents"),
    ("rebuild", "Rebuilding"),
]

DOCUMENT_COLUMNS = [
    ("item_id", "Item ID"),
    ("title", "Title"),
    ("status", "Status"),
    ("problem", "Problem"),
    ("passage_count", "Passages"),
]

FILE_COLUMNS = [
    ("id", "File ID"),
    ("filename", "File"),
    ("status", "Status"),
]

PASSAGE_COLUMNS = [
    ("position", "Position"),
    ("first_page", "Page"),
    ("text", "Text"),
]

QUERY_RESULT_COLUMNS = [
    ("similarity", "Similarity"),
    ("source", "Source"),
    ("data", "Passage"),
]



@app.command("list")
def list_kbs(
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """List your knowledge bases."""
    fmt = output or get_output_format()
    with get_client() as client:
        resp = client.get("/creator/knowledgebases/user")
    kbs = resp.get("knowledge_bases", [])
    format_output(kbs, KB_LIST_COLUMNS, fmt)


@app.command("list-shared")
def list_shared_kbs(
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """List shared knowledge bases."""
    fmt = output or get_output_format()
    with get_client() as client:
        resp = client.get("/creator/knowledgebases/shared")
    kbs = resp.get("knowledge_bases", [])
    format_output(kbs, KB_LIST_COLUMNS, fmt)


@app.command("get")
def get_kb(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Get details of a knowledge base."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/knowledgebases/kb/{kb_id}")
    display = data
    if fmt != "json":
        rows = data.get("documents", data.get("files")) or []
        display = {**data, "documents": len(rows), "rebuild": bool(data.get("rebuild"))}
    format_output(display, KB_LIST_COLUMNS, fmt, detail_fields=KB_DETAIL_FIELDS)


@app.command("create")
def create_kb(
    name: str = typer.Argument(..., help="Knowledge base name."),
    description: str = typer.Option("", "--description", "-d", help="Description."),
    passage_bytes: Optional[int] = typer.Option(None, "--passage-bytes", help="Size of its passages."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Create an empty knowledge base. Fill it with 'lamb kb add'."""
    fmt = output or get_output_format()
    body: dict = {"name": name, "description": description}
    if passage_bytes is not None:
        body["passage_bytes"] = passage_bytes
    with get_client() as client:
        data = client.post("/creator/knowledgebases", json=body)
        data = {**data, "id": data["kb_id"], "description": description, "is_owner": True, "is_shared": False,
                "legacy": False}
    print_success(f"Knowledge base created: {data['id']}")
    format_output(data, KB_LIST_COLUMNS, fmt)


@app.command("update")
def update_kb(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    name: Optional[str] = typer.Option(None, "--name", "-n", help="New name."),
    description: Optional[str] = typer.Option(None, "--description", "-d", help="New description."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Update a knowledge base."""
    body: dict = {}
    if name is not None:
        body["name"] = name
    if description is not None:
        body["description"] = description
    if not body:
        print_error("No fields to update. Provide at least one option.")
        raise typer.Exit(1)
    with get_client() as client:
        data = client.patch(f"/creator/knowledgebases/kb/{kb_id}", json=body)
    print_success(data.get("message", "Knowledge base updated.") if isinstance(data, dict) else "Knowledge base updated.")


@app.command("delete")
def delete_kb(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    confirm: bool = typer.Option(False, "--confirm", "-y", help="Skip confirmation prompt."),
) -> None:
    """Delete a knowledge base."""
    if not confirm:
        typer.confirm(f"Delete knowledge base {kb_id}?", abort=True)
    with get_client() as client:
        data = client.delete(f"/creator/knowledgebases/kb/{kb_id}")
    msg = data.get("message", "Knowledge base deleted.") if isinstance(data, dict) else "Knowledge base deleted."
    print_success(msg)


@app.command("share")
def share_kb(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    enable: bool = typer.Option(None, "--enable/--disable", help="Enable or disable sharing."),
) -> None:
    """Enable or disable sharing for a knowledge base."""
    if enable is None:
        print_error("Specify --enable or --disable.")
        raise typer.Exit(1)
    with get_client() as client:
        client.put(f"/creator/knowledgebases/kb/{kb_id}/share", json={"is_shared": enable})
    state = "enabled" if enable else "disabled"
    print_success(f"Sharing {state} for knowledge base {kb_id}.")


def _rows(data: dict) -> list[dict]:
    """Every document being prepared or in use, a rebuild included."""
    return [*data.get("documents", []), *(data.get("rebuild") or {}).get("documents", [])]


def _wait(client, kb_id: str, timeout: float, interval: float = 2.0) -> dict:
    """Ask until nothing is being prepared."""
    until = time.monotonic() + timeout
    while True:
        data = client.get(f"/creator/knowledgebases/kb/{kb_id}")
        busy = [row for row in _rows(data) if row["status"] in ("importing", "pending", "processing")
                or row.get("update") == "running"]  # Corrected: its earlier passages still answer.
        if not busy:
            return data
        if time.monotonic() >= until:
            print_error(f"{len(busy)} documents are still being prepared. LAMB goes on without this command.")
            raise typer.Exit(1)
        time.sleep(interval)


def _report(data: dict, fmt: str) -> None:
    """Show the documents. A failed one makes the command fail, so a script notices."""
    format_output(data if fmt == "json" else data["documents"], DOCUMENT_COLUMNS, fmt)
    failed = [row for row in _rows(data) if "failed" in (row["status"], row.get("update"))]
    if failed:
        print_error(f"{len(failed)} documents failed. Add them again to retry.")
        raise typer.Exit(1)


@app.command("documents")
def list_documents(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """List its documents and their state."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/knowledgebases/kb/{kb_id}")
    if data.get("legacy"):
        format_output(data.get("files", []), FILE_COLUMNS, fmt)
    else:
        format_output(data["documents"], DOCUMENT_COLUMNS, fmt)


@app.command("add")
def add_documents(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    library_id: str = typer.Argument(..., help="Library that holds the documents."),
    item_ids: Optional[list[str]] = typer.Argument(None, help="Item IDs, see 'lamb library items'."),
    everything: bool = typer.Option(False, "--all", help="Add every document of the library."),
    wait: bool = typer.Option(False, "--wait", help="Wait until they are ready."),
    timeout: float = typer.Option(600, "--timeout", help="Seconds to wait."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Add documents of a library. LAMB prepares them in the background."""
    fmt = output or get_output_format()
    if everything == bool(item_ids):
        print_error("Name the items, or use --all.")
        raise typer.Exit(1)
    route = f"/creator/knowledgebases/kb/{kb_id}/documents"
    with get_client(timeout=120.0) as client:
        wanted = list(item_ids or [])
        while everything:
            page = client.get(f"/creator/libraries/{library_id}/items", params={"limit": 100, "offset": len(wanted)})
            wanted += [item["id"] for item in page["items"]]
            everything = bool(page["items"]) and len(wanted) < page["total"]
        if not wanted:
            print_error("The library is empty.")
            raise typer.Exit(1)
        for start in range(0, len(wanted), 100):
            data = client.post(route, json={"library_id": library_id, "item_ids": wanted[start:start + 100]})
        print_success(f"Added {len(wanted)} document{'s' if len(wanted) != 1 else ''}.")
        if wait:
            _report(_wait(client, kb_id, timeout), fmt)
            return
    format_output(data if fmt == "json" else data["documents"], DOCUMENT_COLUMNS, fmt)


@app.command("wait")
def wait_for_documents(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    timeout: float = typer.Option(600, "--timeout", help="Seconds to wait."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Wait until its documents, or its rebuild, are ready."""
    fmt = output or get_output_format()
    with get_client() as client:
        _report({"documents": [], **_wait(client, kb_id, timeout)}, fmt)


@app.command("remove")
def remove_document(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    item_id: str = typer.Argument(..., help="Item ID, see 'lamb kb documents'."),
    confirm: bool = typer.Option(False, "--confirm", "-y", help="Skip confirmation prompt."),
) -> None:
    """Remove a document from a knowledge base. It stays in its library."""
    if not confirm:
        typer.confirm(f"Remove document {item_id} from knowledge base {kb_id}?", abort=True)
    with get_client() as client:
        client.delete(f"/creator/knowledgebases/kb/{kb_id}/documents/{item_id}")
    print_success("Document removed. It is still in its library.")


@app.command("passages")
def list_passages(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    item_id: str = typer.Argument(..., help="Item ID, see 'lamb kb documents'."),
    limit: int = typer.Option(50, "--limit", "-l", help="Max results."),
    offset: int = typer.Option(0, "--offset", help="Skip count."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Show how a document was cut into passages."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/knowledgebases/kb/{kb_id}/documents/{item_id}/passages",
                          params={"limit": limit, "offset": offset})
    format_output(data if fmt == "json" else data["passages"], PASSAGE_COLUMNS, fmt)


@app.command("rebuild")
def rebuild_kb(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    passage_bytes: Optional[int] = typer.Option(None, "--passage-bytes", help="New size of its passages."),
    cancel: bool = typer.Option(False, "--cancel", help="Stop a rebuild and keep the passages in use."),
    wait: bool = typer.Option(False, "--wait", help="Wait until it is ready."),
    timeout: float = typer.Option(600, "--timeout", help="Seconds to wait."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Prepare every document again with the organization's current embedding model.

    The knowledge base answers as before until the rebuild ends.
    """
    route = f"/creator/knowledgebases/kb/{kb_id}/rebuild"
    with get_client() as client:
        if cancel:
            client.delete(route)
            print_success("Rebuild stopped.")
            return
        client.post(route, json={} if passage_bytes is None else {"passage_bytes": passage_bytes})
        print_success("Rebuild started.")
        if wait:
            _report(_wait(client, kb_id, timeout), output or get_output_format())


@app.command("query")
def query_kb(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    query_text: str = typer.Argument(..., help="Query text."),
    top_k: Optional[int] = typer.Option(None, "--top-k", "-k", help="Number of passages."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Show the passages closest to a question."""
    fmt = output or get_output_format()
    body: dict = {"query_text": query_text}
    if top_k is not None:
        body["plugin_params"] = {"top_k": top_k}
    with get_client(timeout=120.0) as client:
        data = client.post(f"/creator/knowledgebases/kb/{kb_id}/query", json=body)
    results = data if isinstance(data, list) else data.get("results", [])
    if fmt != "json":
        for row in results:
            metadata = row.get("metadata") or {}
            row["source"] = metadata.get("title") or metadata.get("filename") or ""
            if isinstance(row.get("data"), str) and len(row["data"]) > 80:
                row["data"] = row["data"][:77] + "..."
    format_output(results, QUERY_RESULT_COLUMNS, fmt)


@app.command("delete-file")
def delete_file(
    kb_id: str = typer.Argument(..., help="Knowledge base ID."),
    file_id: str = typer.Argument(..., help="File ID to delete."),
    confirm: bool = typer.Option(False, "--confirm", "-y", help="Skip confirmation prompt."),
) -> None:
    """Delete a file from a knowledge base on the old KB Server."""
    if not confirm:
        typer.confirm(f"Delete file {file_id} from knowledge base {kb_id}?", abort=True)
    with get_client() as client:
        data = client.delete(f"/creator/knowledgebases/kb/{kb_id}/files/{file_id}")
    msg = data.get("message", "File deleted.") if isinstance(data, dict) else "File deleted."
    print_success(msg)


@app.command("move")
def show_move(
    kb_id: str = typer.Argument(..., help="ID of a knowledge base on the old KB Server."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Show its files and the state of their copies in a new knowledge base."""
    with get_client() as client:
        moves.show(client.get(f"/creator/knowledgebases/kb/{kb_id}/move"), output or get_output_format())


@app.command("move-prepare")
def prepare_move(
    kb_id: str = typer.Argument(..., help="ID of a knowledge base on the old KB Server."),
    wait: bool = typer.Option(False, "--wait", help="Wait until the new one is ready."),
    timeout: float = typer.Option(600, "--timeout", help="Seconds to copy and wait."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Copy its files to a library and build a new knowledge base. The old one stays."""
    route = f"/creator/knowledgebases/kb/{kb_id}/move"
    with get_client(timeout=180.0) as client:
        moves.show(moves.prepare(client, route, route, wait, timeout), output or get_output_format())
