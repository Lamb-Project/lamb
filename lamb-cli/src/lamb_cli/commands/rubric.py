"""Rubric management commands — lamb rubric *."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path
from typing import Optional

import typer

from lamb_cli.client import get_client
from lamb_cli.config import get_output_format
from lamb_cli.output import format_output, print_error, print_json, print_success, stderr_console

app = typer.Typer(help="Manage rubrics (EvaluAItor).")

RUBRIC_LIST_COLUMNS = [
    ("rubric_id", "Rubric ID"),
    ("title", "Title"),
    ("description", "Description"),
    ("_criteria_count", "Criteria"),
    ("_max_score", "Max Score"),
    ("is_public", "Public"),
]

RUBRIC_DETAIL_FIELDS = [
    ("rubric_id", "Rubric ID"),
    ("title", "Title"),
    ("description", "Description"),
    ("_subject", "Subject"),
    ("_grade_level", "Grade Level"),
    ("_scoring_type", "Scoring Type"),
    ("_max_score", "Max Score"),
    ("_criteria_summary", "Criteria"),
    ("is_public", "Public"),
    ("is_showcase", "Showcase"),
    ("owner_email", "Owner"),
    ("organization_slug", "Organization"),
    ("created_at", "Created At"),
    ("updated_at", "Updated At"),
]


def _enrich_rubric(r: dict) -> dict:
    """Add computed display fields from rubric_data."""
    rd = r.get("rubric_data") or {}
    meta = rd.get("metadata") or {}
    criteria = rd.get("criteria") or []
    r["_criteria_count"] = len(criteria)
    r["_max_score"] = rd.get("maxScore", "")
    r["_scoring_type"] = rd.get("scoringType", "")
    r["_subject"] = meta.get("subject", "")
    r["_grade_level"] = meta.get("gradeLevel", "")
    # Build criteria summary: "Name (weight%) | Name (weight%) | ..."
    parts = []
    for c in criteria:
        parts.append(f"{c['name']} ({c.get('weight', '')}%)")
    r["_criteria_summary"] = " | ".join(parts)
    return r


def _enrich_list(rubrics: list[dict]) -> list[dict]:
    """Enrich a list of rubrics with computed fields."""
    return [_enrich_rubric(r) for r in rubrics]


@app.command("list")
def list_rubrics(
    limit: int = typer.Option(50, "--limit", "-l", help="Maximum number of rubrics."),
    offset: int = typer.Option(0, "--offset", help="Pagination offset."),
    search: Optional[str] = typer.Option(None, "--search", "-s", help="Search by title or description."),
    subject: Optional[str] = typer.Option(None, "--subject", help="Filter by subject."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """List your rubrics."""
    fmt = output or get_output_format()
    params: dict = {"tab": "my", "limit": limit, "offset": offset}
    if search:
        params["search"] = search
    if subject:
        params["subject"] = subject
    with get_client() as client:
        resp = client.get("/creator/rubrics", params=params)
    rubrics = resp.get("rubrics", []) if isinstance(resp, dict) else []
    if fmt == "json":
        print_json(rubrics)
    else:
        format_output(_enrich_list(rubrics), RUBRIC_LIST_COLUMNS, fmt)


@app.command("list-public")
def list_public_rubrics(
    limit: int = typer.Option(50, "--limit", "-l", help="Maximum number of rubrics."),
    offset: int = typer.Option(0, "--offset", help="Pagination offset."),
    search: Optional[str] = typer.Option(None, "--search", "-s", help="Search by title or description."),
    subject: Optional[str] = typer.Option(None, "--subject", help="Filter by subject."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """List public rubrics (templates)."""
    fmt = output or get_output_format()
    params: dict = {"tab": "templates", "limit": limit, "offset": offset}
    if search:
        params["search"] = search
    if subject:
        params["subject"] = subject
    with get_client() as client:
        resp = client.get("/creator/rubrics", params=params)
    rubrics = resp.get("rubrics", []) if isinstance(resp, dict) else []
    if fmt == "json":
        print_json(rubrics)
    else:
        format_output(_enrich_list(rubrics), RUBRIC_LIST_COLUMNS, fmt)


@app.command("get")
def get_rubric(
    rubric_id: str = typer.Argument(..., help="Rubric UUID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Get details of a rubric."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/rubrics/{rubric_id}")
    if fmt == "json":
        print_json(data)
    else:
        format_output(_enrich_rubric(data), RUBRIC_LIST_COLUMNS, fmt, detail_fields=RUBRIC_DETAIL_FIELDS)


@app.command("delete")
def delete_rubric(
    rubric_id: str = typer.Argument(..., help="Rubric UUID."),
    confirm: bool = typer.Option(False, "--confirm", "-y", help="Skip confirmation prompt."),
) -> None:
    """Delete a rubric."""
    if not confirm:
        typer.confirm(f"Delete rubric {rubric_id}?", abort=True)
    with get_client() as client:
        client.delete(f"/creator/rubrics/{rubric_id}")
    print_success(f"Rubric {rubric_id} deleted.")


@app.command("duplicate")
def duplicate_rubric(
    rubric_id: str = typer.Argument(..., help="Rubric UUID to duplicate."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Duplicate a rubric."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.post(f"/creator/rubrics/{rubric_id}/duplicate", headers={"Idempotency-Key": str(uuid.uuid4())})
    new_id = data.get("rubric_id", "") if isinstance(data, dict) else ""
    print_success(f"Rubric duplicated: {new_id}")
    if isinstance(data, dict):
        if fmt == "json":
            print_json(data)
        else:
            format_output(_enrich_rubric(data), RUBRIC_LIST_COLUMNS, fmt, detail_fields=RUBRIC_DETAIL_FIELDS)


@app.command("export")
def export_rubric(
    rubric_id: str = typer.Argument(..., help="Rubric UUID to export."),
    format_: str = typer.Option("json", "--format", "-f", help="Export format: json or md (markdown)."),
    file: Optional[Path] = typer.Option(None, "--file", help="Write to file instead of stdout."),
) -> None:
    """Export a rubric as JSON or markdown."""
    if format_ not in ("json", "md", "markdown"):
        print_error("Format must be 'json' or 'md'.")
        raise typer.Exit(1)
    endpoint = "markdown" if format_ in ("md", "markdown") else "json"
    with get_client() as client:
        data = client.get(f"/creator/rubrics/{rubric_id}/export/{endpoint}")
    if endpoint == "json":
        text = json.dumps(data, indent=2, default=str, ensure_ascii=False)
    else:
        text = data if isinstance(data, str) else str(data)
    if file:
        file.write_text(text + "\n", encoding="utf-8")
        print_success(f"Exported rubric to {file}.")
    else:
        sys.stdout.write(text + "\n")


@app.command("import")
def import_rubric(
    file: Path = typer.Argument(..., help="JSON file to import."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Import a rubric from a JSON file."""
    if not file.exists():
        print_error(f"File not found: {file}")
        raise typer.Exit(1)
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.upload_file("/creator/rubrics/import", str(file), headers={"Idempotency-Key": str(uuid.uuid4())})
    # API returns {"success": true, "rubric": {...}} — unwrap
    rubric = data.get("rubric", data) if isinstance(data, dict) else data
    new_id = rubric.get("rubric_id", "") if isinstance(rubric, dict) else ""
    print_success(f"Rubric imported: {new_id}")
    if isinstance(rubric, dict):
        if fmt == "json":
            print_json(rubric)
        else:
            format_output(_enrich_rubric(rubric), RUBRIC_LIST_COLUMNS, fmt, detail_fields=RUBRIC_DETAIL_FIELDS)


@app.command("share")
def share_rubric(
    rubric_id: str = typer.Argument(..., help="Rubric UUID."),
    enable: bool = typer.Option(None, "--enable/--disable", help="Enable or disable public visibility."),
) -> None:
    """Enable or disable public visibility for a rubric."""
    if enable is None:
        print_error("Specify --enable or --disable.")
        raise typer.Exit(1)
    with get_client() as client:
        client.put(f"/creator/rubrics/{rubric_id}/visibility", data={"is_public": str(enable).lower()})
    state = "public" if enable else "private"
    print_success(f"Rubric {rubric_id} is now {state}.")


@app.command("generate")
def generate_rubric(
    prompt: str = typer.Argument(..., help="Natural language description of the rubric to generate."),
    language: str = typer.Option("en", "--language", "--lang", help="Language: en, es, eu, ca."),
    model: Optional[str] = typer.Option(None, "--model", "-m", help="LLM model override."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
    save_to: Optional[Path] = typer.Option(None, "--save-to", help="Save generated rubric JSON to file."),
) -> None:
    """Generate a rubric using AI (preview only, does not save).

    The generated rubric is returned as a preview. Use --save-to to write
    the rubric JSON to a file, which can then be imported with 'lamb rubric import'.
    """
    fmt = output or get_output_format()
    body: dict = {"prompt": prompt, "language": language}
    if model:
        body["model"] = model
    with get_client() as client:
        data = client.post("/creator/rubrics/ai-generate", json=body, headers={"Idempotency-Key": str(uuid.uuid4())})
    if not isinstance(data, dict):
        print_error("Unexpected response from server.")
        raise typer.Exit(2)
    if not data.get("success"):
        print_error(data.get("error", "AI generation failed."))
        if data.get("raw_response"):
            stderr_console.print(f"[dim]Raw response: {data['raw_response'][:500]}[/dim]")
        raise typer.Exit(2)
    if data.get("explanation"):
        stderr_console.print(f"[dim]{data['explanation']}[/dim]")
    rubric = data.get("rubric", {})
    if save_to:
        # Add rubricId if missing so the file can be imported directly
        if "rubricId" not in rubric:
            rubric["rubricId"] = str(uuid.uuid4())
        save_to.write_text(
            json.dumps(rubric, indent=2, default=str, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print_success(f"Rubric saved to {save_to} (importable with 'lamb rubric import').")
    if fmt == "json":
        print_json(rubric)
    else:
        # Show the markdown preview if available, otherwise show structured data
        md = data.get("markdown")
        if md and fmt != "plain":
            sys.stdout.write(md + "\n")
        elif rubric:
            # Wrap rubric in the same shape as a full rubric record for display
            display = {"rubric_data": rubric, "rubric_id": rubric.get("rubricId", "")}
            format_output(_enrich_rubric(display), RUBRIC_LIST_COLUMNS, fmt, detail_fields=RUBRIC_DETAIL_FIELDS)


def _apply_weights(criteria, value):
    """Change named weights without asking an agent to reproduce criteria/level IDs."""
    import copy
    import math
    weights = json.loads(value)
    if not isinstance(weights, dict) or not weights:
        raise ValueError('weights must be a nonempty JSON object of exact criterion names and percentages')
    result = copy.deepcopy(criteria)
    for name, weight in weights.items():
        matches = [c for c in result if c.get('name') == name]
        if len(matches) != 1:
            raise ValueError(f'Criterion name must match exactly one existing criterion: {name}')
        if type(weight) not in (int, float) or not math.isfinite(weight) or not 0 <= weight <= 100:
            raise ValueError('Weights must be finite numbers between 0 and 100')
        matches[0]['weight'] = weight
    all_weights = [c.get('weight', 0) for c in result]
    if any(type(w) not in (int, float) or not math.isfinite(w) or not 0 <= w <= 100 for w in all_weights):
        raise ValueError('Every resulting weight must be a finite percentage')
    original_total = sum(c.get('weight', 0) for c in criteria)
    incremental_repair = len(weights) == 1 and len(criteria) > 1 and not math.isclose(original_total, 100, abs_tol=0.000001)
    if not incremental_repair and not math.isclose(sum(all_weights), 100, abs_tol=0.000001):
        raise ValueError('Resulting criterion weights must total 100; provide all changed weights together')
    return result


def _authoring_form(current, changes):
    current = current.get('rubric', current)
    raw = current.get('rubric_data', current)
    raw = json.loads(raw) if isinstance(raw, str) else raw
    meta = raw.get('metadata', {})
    form = {'title':raw.get('title',current.get('title','')), 'description':raw.get('description',''),
            'subject':meta.get('subject',''), 'gradeLevel':meta.get('gradeLevel',''),
            'scoringType':raw.get('scoringType','points'), 'maxScore':raw.get('maxScore',10),
            'criteria':raw.get('criteria',[])}
    form.update({k:v for k,v in changes.items() if v is not None and k != "weights"})
    criteria = json.loads(form['criteria']) if isinstance(form['criteria'],str) else form['criteria']
    if not isinstance(criteria,list) or not criteria or not all(isinstance(c,dict) for c in criteria):
        raise ValueError('Criteria must be a nonempty JSON array of criterion objects')
    if changes.get('weights') is not None:
        if changes.get('criteria') is not None: raise ValueError('Use either --weights or --criteria, not both')
        criteria = _apply_weights(criteria, changes['weights'])
    if not form['title'].strip():raise ValueError('Title is required')
    form['criteria']=json.dumps(criteria,ensure_ascii=False)
    return form


@app.command('create')
def create_rubric(
    title: str = typer.Argument(..., help='Rubric title.'),
    criteria: str = typer.Option(..., '--criteria', help='JSON array of criteria with levels and weights.'),
    description: str = typer.Option('', '--description'),
    subject: str = typer.Option('', '--subject'),
    grade_level: str = typer.Option('', '--grade-level'),
    scoring_type: str = typer.Option('points', '--scoring-type'),
    max_score: float = typer.Option(10, '--max-score'),
    output: str = typer.Option(None, '-o', '--output'),
):
    """Create a rubric from explicit criteria; the API validates the rubric schema."""
    try:
        form=_authoring_form({},dict(title=title,criteria=criteria,description=description,subject=subject,
                                    gradeLevel=grade_level,scoringType=scoring_type,maxScore=max_score))
    except (ValueError,TypeError) as e:
        print_error(str(e));raise typer.Exit(1)
    with get_client() as client:
        data=client.post('/creator/rubrics', data=form, headers={'Idempotency-Key': str(uuid.uuid4())})
    format_output(data.get('rubric',data),RUBRIC_LIST_COLUMNS,output or get_output_format())


@app.command('update')
def update_rubric(
    rubric_id: str = typer.Argument(..., help='Rubric ID.'),
    title: Optional[str] = typer.Option(None, '--title'),
    criteria: Optional[str] = typer.Option(None, '--criteria', help='Replacement criteria JSON array.'),
    weights: Optional[str] = typer.Option(None, '--weights', help='JSON object of exact criterion names and new percentage weights; preserves level and criterion IDs.'),
    description: Optional[str] = typer.Option(None, '--description'),
    subject: Optional[str] = typer.Option(None, '--subject'),
    grade_level: Optional[str] = typer.Option(None, '--grade-level'),
    scoring_type: Optional[str] = typer.Option(None, '--scoring-type'),
    max_score: Optional[float] = typer.Option(None, '--max-score'),
    output: str = typer.Option(None, '-o', '--output'),
):
    """Edit selected rubric fields, preserving unspecified criteria and settings."""
    changes=dict(title=title,criteria=criteria,weights=weights,description=description,subject=subject,
                 gradeLevel=grade_level,scoringType=scoring_type,maxScore=max_score)
    if not any(v is not None for v in changes.values()):
        print_error('Provide at least one field to update');raise typer.Exit(1)
    with get_client() as client:
        current=client.get('/creator/rubrics/'+rubric_id)
        try:form=_authoring_form(current,changes)
        except (ValueError,TypeError) as e:
            print_error(str(e));raise typer.Exit(1)
        if current.get("revision"):
            form["revision"] = current["revision"]
        data=client.put('/creator/rubrics/'+rubric_id,data=form)
    format_output(data.get('rubric',data),RUBRIC_LIST_COLUMNS,output or get_output_format())
