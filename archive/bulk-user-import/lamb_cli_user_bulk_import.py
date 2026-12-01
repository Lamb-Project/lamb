@app.command("bulk-import")
def bulk_import(
    file: str = typer.Argument(..., help="Path to JSON file with user data."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate only, do not create users."),
    org: Optional[str] = typer.Option(None, "--org", help="Organization slug (admin only)."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Bulk import users from a JSON file.

    File format: {"version": "1.0", "users": [{"email": "...", "name": "...", ...}]}

    Use --dry-run to validate the file without creating users.
    """
    fmt = output or get_output_format()
    if not os.path.isfile(file):
        print_error(f"File not found: {file}")
        raise typer.Exit(1)

    with open(file, encoding="utf-8") as f:
        payload = json.load(f)

    params: dict = {}
    if org:
        params["org"] = org

    endpoint = "/creator/admin/org-admin/users/bulk-import/validate" if dry_run else "/creator/admin/org-admin/users/bulk-import/execute"

    with get_client() as client:
        data = client.post(endpoint, json=payload, params=params)

    if dry_run:
        print_success("Validation complete.")
    else:
        print_success("Bulk import complete.")
    format_output(data, USER_LIST_COLUMNS, fmt)
