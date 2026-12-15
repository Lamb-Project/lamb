"""Test case and evaluation commands — lamb test *."""

from __future__ import annotations

import json
from typing import Optional

import typer
import httpx
from rich.console import Console
from rich.markdown import Markdown

from lamb_cli.client import get_client
from lamb_cli.config import get_output_format
from lamb_cli.errors import NetworkError
from lamb_cli.output import format_output, print_error, print_json, print_success

app = typer.Typer(help="Test cases, run tests, and evaluate assistants.")

console = Console()
err_console = Console(stderr=True)

SCENARIO_COLUMNS = [
    ("id", "ID"),
    ("title", "Title"),
    ("scenario_type", "Type"),
    ("_msg_count", "Messages"),
    ("created_by", "Created By"),
    ("created_at", "Created"),
]

RUN_COLUMNS = [
    ("id", "Run ID"),
    ("scenario_id", "Test case"),
    ("model_used", "Model"),
    ("_response_preview", "Response"),
    ("_tokens", "Tokens"),
    ("elapsed_ms", "Time (ms)"),
    ("created_at", "Created"),
]

EVAL_COLUMNS = [
    ("id", "Eval ID"),
    ("test_run_id", "Run ID"),
    ("evaluator", "By"),
    ("verdict", "Verdict"),
    ("notes", "Notes"),
    ("created_at", "Created"),
]


def _enrich_scenario(s: dict) -> dict:
    s["_msg_count"] = len(s.get("messages", []))
    return s


def _enrich_run(r: dict) -> dict:
    resp = r.get("response", "")
    r["_response_preview"] = (resp[:80] + "...") if len(resp) > 80 else resp
    usage = r.get("token_usage", {})
    r["_tokens"] = usage.get("total_tokens", "")
    return r


# ------------------------------------------------------------------
# Scenarios
# ------------------------------------------------------------------

@app.command("scenarios", hidden=True)
@app.command("cases")
def list_scenarios(
    assistant_id: int = typer.Argument(..., help="Assistant ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format."),
) -> None:
    """List test cases for an assistant."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/assistant/{assistant_id}/tests/scenarios")
    scenarios = data if isinstance(data, list) else []
    if fmt == "json":
        print_json(scenarios)
    else:
        format_output([_enrich_scenario(s) for s in scenarios], SCENARIO_COLUMNS, fmt)


@app.command("add")
def add_scenario(
    assistant_id: int = typer.Argument(..., help="Assistant ID."),
    title: str = typer.Argument(..., help="Test case title."),
    message: Optional[str] = typer.Option(None, "--message", "-m", help="Single user message (for single-turn)."),
    messages_json: Optional[str] = typer.Option(None, "--messages", help="Inline JSON array of role/content messages."),
    messages_file: Optional[str] = typer.Option(None, "--messages-file", "-f", help="JSON file with messages array."),
    description: Optional[str] = typer.Option(None, "--description", "-d", help="Description."),
    expected: Optional[str] = typer.Option(None, "--expected", "-e", help="Expected behavior."),
    scenario_type: str = typer.Option("single_turn", "--type", "-t", help="Type: single_turn, multi_turn, adversarial."),
    output: str = typer.Option(None, "-o", "--output", help="Output format."),
) -> None:
    """Add a test case."""
    fmt = output or get_output_format()

    if sum(bool(v) for v in [message, messages_file, messages_json]) != 1:
        print_error('Provide exactly one of --message, --messages, or --messages-file.')
        raise typer.Exit(1)
    if not title.strip():
        print_error("Give this test case a title.")
        raise typer.Exit(1)
    if messages_json or messages_file:
        from pathlib import Path
        try:
            raw = Path(messages_file).read_text(encoding="utf-8") if messages_file else messages_json
            messages = json.loads(raw)
        except (OSError, ValueError):
            print_error("Could not read the test messages. Provide a readable UTF-8 JSON array.")
            raise typer.Exit(1) from None
    else:
        messages = [{"role": "user", "content": message}]
    if not isinstance(messages, list) or not messages or not all(
        isinstance(m, dict) and m.get("role") in ("user", "assistant", "system")
        and isinstance(m.get("content"), str) and m["content"].strip() for m in messages
    ):
        print_error("Provide test messages with a user, assistant or system role and nonempty text.")
        raise typer.Exit(1)

    body: dict = {
        "title": title,
        "messages": messages,
        "scenario_type": scenario_type,
    }
    if description:
        body["description"] = description
    if expected:
        body["expected_behavior"] = expected

    with get_client() as client:
        data = client.post(f"/creator/assistant/{assistant_id}/tests/scenarios", json=body)
    print_success(f"Test case created: {data.get('id', '')}")
    if fmt == "json":
        print_json(data)


@app.command("update")
def update_scenario(
    assistant_id: int = typer.Argument(..., help="Assistant ID."),
    scenario_id: str = typer.Argument(..., help="Existing test case ID."),
    title: Optional[str] = typer.Option(None, "--title", help="New title."),
    message: Optional[str] = typer.Option(None, "--message", "-m", help="Replace messages with one user message."),
    description: Optional[str] = typer.Option(None, "--description", "-d", help="New description; empty clears it."),
    expected: Optional[str] = typer.Option(None, "--expected", "-e", help="New expected behavior; empty clears it."),
    scenario_type: Optional[str] = typer.Option(None, "--type", "-t", help="New test case type."),
    output: str = typer.Option(None, "-o", "--output", help="Output format."),
) -> None:
    """Edit a saved test case, preserving fields omitted from the command."""
    body = {k:v for k,v in {"title":title,"description":description,
        "expected_behavior":expected,"scenario_type":scenario_type}.items() if v is not None}
    if title is not None and not title.strip():
        print_error("Give this test case a title.")
        raise typer.Exit(1)
    if message is not None:
        if not message.strip():
            print_error("Provide nonempty test message text.")
            raise typer.Exit(1)
        body["messages"] = [{"role":"user","content":message}]
    if not body:
        print_error("Provide at least one field to update.")
        raise typer.Exit(1)
    with get_client() as client:
        data = client.put(f"/creator/assistant/{assistant_id}/tests/scenarios/{scenario_id}", json=body)
    print_success(f"Test case updated: {scenario_id}")
    if (output or get_output_format()) == "json":
        print_json(data)


@app.command("scenario-detail", hidden=True)
@app.command("case-detail")
def get_scenario(
    scenario_id: str = typer.Argument(..., help="Test case ID."),
    assistant_id: int = typer.Argument(..., help="Assistant ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format."),
) -> None:
    """Get test case details."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/assistant/{assistant_id}/tests/scenarios/{scenario_id}")
    if fmt == "json":
        print_json(data)
    else:
        console.print(f"[bold]{data.get('title', '')}[/bold] ({data.get('scenario_type', '')})")
        if data.get("description"):
            console.print(f"  {data['description']}")
        if data.get("expected_behavior"):
            console.print(f"  [dim]Expected: {data['expected_behavior']}[/dim]")
        console.print()
        for msg in data.get("messages", []):
            role = msg.get("role", "?")
            console.print(f"  [{role}] {msg.get('content', '')}")


@app.command("delete-scenario", hidden=True)
@app.command("delete-case")
def delete_scenario(
    scenario_id: str = typer.Argument(..., help="Test case ID."),
    assistant_id: int = typer.Argument(..., help="Assistant ID."),
    confirm: bool = typer.Option(False, "--confirm", "-y", help="Skip confirmation."),
) -> None:
    """Delete a test case."""
    if not confirm:
        typer.confirm(f"Delete test case {scenario_id}?", abort=True)
    with get_client() as client:
        client.delete(f"/creator/assistant/{assistant_id}/tests/scenarios/{scenario_id}")
    print_success(f"Test case {scenario_id} deleted.")


# ------------------------------------------------------------------
# Run tests
# ------------------------------------------------------------------

@app.command("run")
def run_tests(
    assistant_id: int = typer.Argument(..., help="Assistant ID."),
    scenario_id: Optional[str] = typer.Option(None, "--case", "--scenario", "-s", help="Run a specific test case."),
    bypass: bool = typer.Option(False, "--debug", "--bypass", "-b", help="Debug mode: save what the model would receive (prompt and retrieved passages) instead of calling it."),
    timeout: float = typer.Option(900.0, "--timeout", min=1.0, help="Seconds to wait for the batch. A timeout does not cancel server work."),
    output: str = typer.Option(None, "-o", "--output", help="Output format."),
) -> None:
    """Run test cases against an assistant.

    Use --debug to see the full context (system prompt + RAG + processed messages)
    without calling the LLM. Zero tokens consumed. --bypass is the earlier name of the option.
    """
    fmt = output or get_output_format()
    body: dict = {}
    if scenario_id is not None:
        if not scenario_id.strip():
            print_error("Choose a saved test case or omit --case to run all cases.")
            raise typer.Exit(1)
        body["scenario_id"] = scenario_id
    if bypass:
        body["debug_bypass"] = True

    err_console.print("[dim]Running tests...[/dim]")
    try:
        with get_client(timeout=timeout) as client:
            data = client.post(f"/creator/assistant/{assistant_id}/tests/run", json=body)
    except NetworkError as exc:
        if isinstance(exc.__cause__, httpx.TimeoutException):
            raise NetworkError(
                f"Test batch timed out after {timeout:g} seconds. The server may still be processing. "
                f"Inspect 'lamb test runs {assistant_id} -o json' before retrying."
            ) from exc
        raise

    if fmt == "json":
        print_json(data)
        return

    # Single run or batch
    if "runs" in data:
        runs = data["runs"]
        print_success(f"{data.get('count', len(runs))} test(s) completed.")
        for r in runs:
            if "error" in r:
                console.print(f"  [red]FAIL[/red] {r.get('title', r.get('scenario_id', '?'))}: {r['error']}")
            else:
                usage = r.get("token_usage", {})
                tokens = usage.get("total_tokens", "?")
                console.print(
                    f"  [green]OK[/green] {r.get('scenario_id', '?')[:8]}... "
                    f"({r.get('model_used', '?')}, {tokens} tokens, {r.get('elapsed_ms', 0):.0f}ms)"
                )
                resp = r.get("response", "")
                if resp:
                    console.print(f"    {resp[:120]}{'...' if len(resp) > 120 else ''}")
    else:
        # Single run
        usage = data.get("token_usage", {})
        print_success(
            f"Test completed: {data.get('model_used', '?')}, "
            f"{usage.get('total_tokens', '?')} tokens, {data.get('elapsed_ms', 0):.0f}ms"
        )
        console.print()
        console.print(Markdown(data.get("response", "")))


@app.command("runs")
def list_runs(
    assistant_id: int = typer.Argument(..., help="Assistant ID."),
    limit: int = typer.Option(20, "--limit", "-l", help="Max runs to show."),
    output: str = typer.Option(None, "-o", "--output", help="Output format."),
) -> None:
    """List test runs for an assistant."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/assistant/{assistant_id}/tests/runs", params={"limit": limit})
    runs = data if isinstance(data, list) else []
    if fmt == "json":
        print_json(runs)
    else:
        format_output([_enrich_run(r) for r in runs], RUN_COLUMNS, fmt)


@app.command("run-detail")
def get_run_detail(
    run_id: str = typer.Argument(..., help="Test run ID."),
    assistant_id: int = typer.Argument(..., help="Assistant ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format."),
) -> None:
    """Show full test run details (input, output, snapshot)."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/assistant/{assistant_id}/tests/runs/{run_id}")
    if fmt == "json":
        print_json(data)
        return

    console.print(f"[bold]Test Run[/bold] {data.get('id', '')[:12]}...")
    console.print(f"  Model: {data.get('model_used', '?')}")
    console.print(f"  Time: {data.get('elapsed_ms', 0):.0f}ms")
    usage = data.get("token_usage", {})
    if usage:
        console.print(f"  Tokens: {usage.get('prompt_tokens', '?')}→{usage.get('completion_tokens', '?')} ({usage.get('total_tokens', '?')} total)")

    console.print("\n[bold]Input:[/bold]")
    for msg in data.get("input_messages", []):
        console.print(f"  [{msg.get('role', '?')}] {msg.get('content', '')}")

    console.print("\n[bold]Output:[/bold]")
    output_data = data.get("output", {})
    choices = output_data.get("choices", [])
    if choices:
        content = choices[0].get("message", {}).get("content", "")
        console.print(Markdown(content))

    snapshot = data.get("assistant_snapshot", {})
    if snapshot:
        console.print(f"\n[dim]Snapshot: llm={snapshot.get('llm')}, rag={snapshot.get('rag_processor')}[/dim]")


# ------------------------------------------------------------------
# Evaluations
# ------------------------------------------------------------------

@app.command("evaluate")
def evaluate_run(
    run_id: str = typer.Argument(..., help="Test run ID to evaluate."),
    assistant_id: int = typer.Argument(..., help="Assistant ID."),
    verdict: str = typer.Argument(..., help="Verdict: good, bad, or mixed."),
    notes: Optional[str] = typer.Option(None, "--notes", "-n", help="Evaluation notes."),
    evaluator: str = typer.Option('user', '--evaluator', help='Evaluation author: user or legatus. LEGATUS judgments are not human-confirmed.'),
    output: str = typer.Option(None, "-o", "--output", help="Output format."),
) -> None:
    """Submit an evaluation for a test run."""
    fmt = output or get_output_format()
    if verdict not in ("good", "bad", "mixed"):
        print_error("Verdict must be 'good', 'bad', or 'mixed'.")
        raise typer.Exit(1)
    if evaluator not in ('user', 'legatus'):
        print_error('Evaluator must be user or legatus.')
        raise typer.Exit(1)

    body: dict = {"verdict": verdict}
    if evaluator != 'user':
        body['evaluator'] = evaluator
    if notes:
        body["notes"] = notes

    with get_client() as client:
        data = client.post(
            f"/creator/assistant/{assistant_id}/tests/runs/{run_id}/evaluate",
            json=body,
        )
    print_success(f"Evaluation recorded: {verdict}")
    if fmt == "json":
        print_json(data)


@app.command("evaluations")
def list_evaluations(
    assistant_id: int = typer.Argument(..., help="Assistant ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format."),
) -> None:
    """List evaluations for an assistant's test runs."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/assistant/{assistant_id}/tests/evaluations")
    evals = data if isinstance(data, list) else []
    if fmt == "json":
        print_json(evals)
    else:
        format_output(evals, EVAL_COLUMNS, fmt)
