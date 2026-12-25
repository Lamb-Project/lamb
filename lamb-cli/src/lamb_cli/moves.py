"""Move material of the old KB Server, or a single file, to a knowledge base inside LAMB."""

from __future__ import annotations

import time

import typer

from lamb_cli.output import format_output, print_error, print_success

COLUMNS = [("source", "From"), ("filename", "File"), ("status", "Status"), ("problem", "Problem")]


def show(data: dict, fmt: str) -> None:
    """The files of an assistant's sources, or those of one knowledge base."""
    if fmt == "json":
        format_output(data, COLUMNS, fmt)
        return
    rows = []
    for source in data.get("sources", [data]):
        files = source.get("files") or [{"filename": "", "status": "", "problem": source.get("problem")}]
        rows += [{"source": source["name"], **row} for row in files]
        if source.get("new_kb_id"):
            print_success(f"{source['name']}: new knowledge base {source['new_kb_id']}")
    format_output(rows, COLUMNS, fmt)


def prepare(client, prepare_route: str, state_route: str, wait: bool, timeout: float) -> dict:
    """Copy until no file is left, and wait for the new knowledge base when asked."""
    until = time.monotonic() + timeout
    data = client.post(prepare_route, json={})
    while data["to_copy"]:
        if time.monotonic() >= until:
            print_error(f"{data['to_copy']} files are left. Run the command again to go on.")
            raise typer.Exit(1)
        data = client.post(prepare_route, json={})
    while wait and any(source.get("waiting") for source in data.get("sources", [data])):
        if time.monotonic() >= until:
            print_error("The new knowledge base is still being prepared. LAMB goes on without this command.")
            raise typer.Exit(1)
        time.sleep(2)
        data = client.get(state_route)
    return data
