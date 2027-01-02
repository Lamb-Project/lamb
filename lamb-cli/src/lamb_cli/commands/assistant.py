"""Assistant management commands — lamb assistant *."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

import typer

from lamb_cli import moves
from lamb_cli.prompt_filters import apply_prompt_filter_options
from lamb_cli.client import get_client
from lamb_cli.errors import AuthenticationError
from lamb_cli.config import get_output_format
from lamb_cli.output import format_output, print_error, print_success, stderr_console

app = typer.Typer(help="Manage assistants.")

ASSISTANT_LIST_COLUMNS = [
    ("assistant_id", "ID"),
    ("name", "Name"),
    ("description", "Description"),
    ("publish_status", "Published"),
]

ASSISTANT_DETAIL_FIELDS = [
    ("assistant_id", "ID"),
    ("name", "Name"),
    ("description", "Description"),
    ("system_prompt", "System Prompt"),
    ("publish_status", "Published"),
    ("owner", "Owner"),
    ("model_role", "Model Role"),
    ("connector", "Connector"),
    ("llm", "LLM"),
    ("prompt_processor", "Prompt Processor"),
    ("prompt_filters", "Prompt Filters"),
    ("rag_processor", "RAG Processor"),
    ("rag_top_k", "RAG Top-K"),
    ("rag_collection_names", "RAG Collections"),
    ("fixed_document", "Fixed Document"),
]


SERVER_FIELDS = {"id": "assistant_id", "published": "publish_status", "RAG_Top_k": "rag_top_k",
                 "RAG_collections": "rag_collection_names"}


def _shown(row: dict) -> dict:
    """The row with the names of the columns above. JSON output keeps the names of the server."""
    return {**{ours: row[theirs] for theirs, ours in SERVER_FIELDS.items() if theirs in row}, **row}


def _parse_metadata(data: dict) -> dict:
    """Extract metadata fields into top-level keys for display."""
    metadata_str = data.get("metadata") or data.get("api_callback") or ""
    if isinstance(metadata_str, str) and metadata_str:
        try:
            md = json.loads(metadata_str)
            if "model_role" in md:
                data["model_role"] = md["model_role"]
            data.setdefault("connector", md.get("connector", ""))
            data.setdefault("llm", md.get("llm", ""))
            data.setdefault("prompt_processor", md.get("prompt_processor", ""))
            data.setdefault("rag_processor", md.get("rag_processor", ""))
            data.setdefault("prompt_filters", md.get("prompt_filters"))
            data.setdefault("fixed_document", md.get("fixed_document"))
        except (json.JSONDecodeError, AttributeError):
            pass
    elif isinstance(metadata_str, dict):
        if "model_role" in metadata_str:
            data["model_role"] = metadata_str["model_role"]
        data.setdefault("connector", metadata_str.get("connector", ""))
        data.setdefault("llm", metadata_str.get("llm", ""))
        data.setdefault("prompt_processor", metadata_str.get("prompt_processor", ""))
        data.setdefault("rag_processor", metadata_str.get("rag_processor", ""))
        data.setdefault("prompt_filters", metadata_str.get("prompt_filters"))
        data.setdefault("fixed_document", metadata_str.get("fixed_document"))
    return data


def _fetch_capabilities(client) -> dict:
    """Fetch system capabilities (connectors, models, processors)."""
    try:
        return client.get("/creator/assistant/capabilities")
    except AuthenticationError:
        raise
    except Exception:
        return {}


def _fetch_defaults(client) -> dict:
    """Fetch organization assistant defaults."""
    try:
        resp = client.get("/creator/assistant/defaults")
        if isinstance(resp, dict):
            return resp.get("config", resp)
        return {}
    except AuthenticationError:
        raise
    except Exception:
        return {}


def _temperature(value: Optional[str]) -> Optional[str]:
    if value is not None and value not in ("lowest", "standard", "high"):
        raise typer.BadParameter("Choose lowest, standard or high.")
    return value


def _check_choice(role: Optional[str], connector: Optional[str], llm: Optional[str], interactive: bool) -> None:
    if role is not None and role not in ("default", "fast"):
        raise typer.BadParameter("Choose default or fast for --model-role.")
    if role is not None and (llm is not None or connector is not None or interactive):
        raise typer.BadParameter("Use --model-role without --connector, --llm or --interactive.")
    if any(v is not None and not v.strip() for v in (connector, llm)):
        raise typer.BadParameter("A provider and specific model must have nonempty names.")


def _named_options(capabilities: dict) -> dict[str, list[str]]:
    """Only offer organization-enabled models discovered on the current server."""
    policy = capabilities.get("enabled_text_models")
    options = {}
    for connector, info in (capabilities.get("connectors") or {}).items():
        if isinstance(policy, dict) and connector not in policy and connector != "bypass":
            continue
        enabled = policy.get(connector) if isinstance(policy, dict) else None
        found = (info or {}).get("available_llms") or []
        options[connector] = [name for name in found if not isinstance(enabled, list) or name in enabled]
    return options


def _merge_configuration(old: dict, changes: dict) -> dict:
    """Replace a choice as a unit while preserving prompt filters and other plugin fields."""
    metadata = {**old, **changes}
    if "capabilities" in changes:
        metadata["capabilities"] = {**(old.get("capabilities") or {}), **changes["capabilities"]}
    if "model_role" in changes:
        metadata.pop("connector", None)
        metadata.pop("llm", None)
    elif "connector" in changes or "llm" in changes:
        metadata.pop("model_role", None)
        if not metadata.get("connector") or not metadata.get("llm"):
            raise typer.BadParameter("Switching to a specific model requires both --connector and --llm.")
    return metadata


def _saved_metadata(assistant: dict) -> dict:
    raw = assistant.get("metadata") or assistant.get("api_callback") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise typer.BadParameter("Cannot safely edit malformed saved assistant metadata.") from exc
    if not isinstance(raw, dict):
        raise typer.BadParameter("Expected an object for saved assistant metadata.")
    return raw


_CITED_DOCUMENTS = ("Let students open and download the documents cited in their chat. "
                    "Off by default. The system prompt decides whether to cite sources.")
_RETRIEVED_IMAGES = ("Send the figures of the retrieved passages to the model. Needs --vision, "
                     "context_aware_rag and the permission of the organization.")


def _build_metadata(
    connector: Optional[str],
    llm: Optional[str],
    prompt_processor: str,
    rag_processor: str,
    vision: bool = False,
    model_role: Optional[str] = None,
    retrieved_images: bool = False,
    cited_documents: bool = False,
) -> str:
    """Build the metadata JSON string for the assistant."""
    md = {
        "prompt_processor": prompt_processor,
        "rag_processor": rag_processor,
        "capabilities": {
            "vision": vision,
            "retrieved_images": retrieved_images,
            "cited_documents": cited_documents,
        },
    }
    if model_role or (not connector and not llm):
        md["model_role"] = model_role or "default"
    elif connector and llm:
        md.update({"connector": connector, "llm": llm})
    else:
        raise typer.BadParameter("A specific model needs both --connector and --llm.")
    return json.dumps(md)


def _choose_from_list(prompt_text: str, options: list[str], default: str = "") -> str:
    """Interactive chooser: display numbered options and let user pick."""
    stderr_console.print(f"\n[bold]{prompt_text}[/bold]")
    for i, opt in enumerate(options, 1):
        marker = " [green](default)[/green]" if opt == default else ""
        stderr_console.print(f"  {i}. {opt}{marker}")

    while True:
        choice = typer.prompt("Choose", default=default if default in options else "")
        # Accept number or exact name
        if choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < len(options):
                return options[idx]
        elif choice in options:
            return choice
        stderr_console.print(f"[yellow]Enter a number 1-{len(options)} or an exact name.[/yellow]")


def _interactive_wizard(client, current: Optional[dict] = None) -> dict:
    """The two roles need no discovery. Only the specific model path shows provider names."""
    current = current or {}
    capabilities = _fetch_capabilities(client)
    defaults = {**_fetch_defaults(client), **capabilities.get("model_defaults", {})}
    options = {k:v for k,v in _named_options(capabilities).items() if v}
    old_connector = current.get("connector")
    old_model = current.get("llm")
    preferred = current.get("model_role", "default")
    if old_connector and old_model:
        policy = capabilities.get("enabled_text_models")
        disabled = (isinstance(policy, dict) and old_connector != "bypass"
                    and (old_connector not in policy or (isinstance(policy[old_connector], list)
                         and old_model not in policy[old_connector])))
        if disabled:
            stderr_console.print("The previous model is disabled. Saving will use Default unless you choose another.")
        else:
            models = options.setdefault(old_connector, [])
            if old_model not in models:
                models.append(old_model)
            preferred = "specific"

    stderr_console.print("\n[bold cyan]--- Assistant Configuration Wizard ---[/bold cyan]")
    roles = ["default", "fast"] + (["specific"] if options else [])
    choice = _choose_from_list("Select a model role", roles, preferred)
    connector = llm = None
    if choice == "specific":
        connector = _choose_from_list("Select a connector", list(options), old_connector or defaults.get("connector", ""))
        names = options[connector]
        llm = _choose_from_list("Select a model", names, old_model or defaults.get("llm", ""))
    elif choice == "fast" and ((capabilities.get("model_roles") or {}).get("fast") or {}).get("uses_default"):
        stderr_console.print("Fast currently uses Default. The assistant will keep the Fast role.")

    pp = _choose_from_list("Select a prompt processor:", capabilities.get("prompt_processors") or ["simple_augment"],
                           current.get("prompt_processor") or defaults.get("prompt_processor") or "simple_augment")
    rag = _choose_from_list("Select a RAG processor:", capabilities.get("rag_processors") or ["no_rag"],
                            current.get("rag_processor") or defaults.get("rag_processor") or "no_rag")
    flags = current.get("capabilities") or {}
    vision = typer.confirm("Enable vision?", default=flags.get("vision", False))

    retrieved_images = vision and rag == "context_aware_rag" and bool(capabilities.get("retrieved_images")) and typer.confirm(
        "Include images from retrieved passages?", default=flags.get("retrieved_images", False))

    cited_documents = rag == "context_aware_rag" and typer.confirm(
        "Let students open and download cited documents?", default=flags.get("cited_documents", False))

    stderr_console.print("\n[bold cyan]--- Configuration Summary ---[/bold cyan]")
    stderr_console.print(f"  Model:            {connector + '/' + llm if connector and llm else choice}")
    stderr_console.print(f"  Prompt Processor: {pp}")
    stderr_console.print(f"  RAG Processor:    {rag}")
    stderr_console.print(f"  Vision:           {vision}")
    return {
        "connector": connector,
        "llm": llm,
        "model_role": None if choice == "specific" else choice,
        "prompt_processor": pp,
        "rag_processor": rag,
        "vision": vision,
        "retrieved_images": retrieved_images,
        "cited_documents": cited_documents,
    }


@app.command("list")
def list_assistants(
    limit: int = typer.Option(50, "--limit", "-l", help="Max results to return."),
    offset: int = typer.Option(0, "--offset", help="Pagination offset."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """List all assistants."""
    fmt = output or get_output_format()
    with get_client() as client:
        resp = client.get("/creator/assistant/get_assistants", params={"limit": limit, "offset": offset})
    assistants = resp.get("assistants", [])
    format_output(assistants if fmt == "json" else [_shown(row) for row in assistants], ASSISTANT_LIST_COLUMNS, fmt)


@app.command("get")
def get_assistant(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Get details of a single assistant."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/assistant/get_assistant/{assistant_id}")
    data = _parse_metadata(data)
    format_output(data if fmt == "json" else _shown(data), ASSISTANT_LIST_COLUMNS, fmt,
                  detail_fields=ASSISTANT_DETAIL_FIELDS)


@app.command("create")
def create_assistant(
    name: str = typer.Argument(..., help="Assistant name."),
    description: str = typer.Option("", "--description", "-d", help="Assistant description."),
    system_prompt: str = typer.Option("", "--system-prompt", "-s", help="System prompt text."),
    system_prompt_file: Optional[Path] = typer.Option(
        None, "--system-prompt-file", help="Read system prompt from file."
    ),
    model_role: Optional[str] = typer.Option(None, "--model-role", help="Follow the organization's default or fast model."),
    connector: Optional[str] = typer.Option(None, "--connector", help="LLM connector (e.g. openai, ollama)."),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM model name (e.g. gpt-4o-mini)."),
    temperature: Optional[str] = typer.Option(None, "--temperature", callback=_temperature, help="Sampling preset: lowest, standard or high."),
    prompt_processor: Optional[str] = typer.Option(None, "--prompt-processor", help="Prompt processor plugin."),
    rag_processor: Optional[str] = typer.Option(None, "--rag-processor", help="RAG processor plugin."),
    rubric_id: Optional[str] = typer.Option(None, "--rubric-id", help="Accessible rubric ID."),
    rubric_format: Optional[str] = typer.Option(None, "--rubric-format", help="Rubric rendering format."),
    fixed_document: Optional[str] = typer.Option(None, "--fixed-document", help="ID of a library document that every answer receives whole (see 'lamb library items')."),
    vision: bool = typer.Option(False, "--vision/--no-vision", help="Enable vision capability."),
    retrieved_images: bool = typer.Option(False, "--retrieved-images/--no-retrieved-images", help=_RETRIEVED_IMAGES),
    cited_documents: bool = typer.Option(False, "--cited-documents/--no-cited-documents", help=_CITED_DOCUMENTS),
    rag_top_k: Optional[int] = typer.Option(None, "--rag-top-k", help="Number of RAG chunks."),
    rag_collections: Optional[str] = typer.Option(
        None, "--rag-collections", help="Comma-separated knowledge base IDs (see 'lamb kb list'); an exact, unambiguous name is resolved to its ID."
    ),
    prompt_template: Optional[str] = typer.Option(None, "--prompt-template", help="Prompt template text."),
    random_filter: Optional[bool] = typer.Option(None, "--random-filter/--no-random-filter", help="Enable/disable random system-prompt integers, fixed at conversation start."),
    notepad: Optional[str] = typer.Option(None, "--notepad", help="Bind a system-prompt page alias to a Notepad ID. Use alias=id or alias=id,other=id."),
    prompt_filters: Optional[str] = typer.Option(None, "--prompt-filters", help='Replace ordered filter definition as JSON {"version":1,"items":[...]}; null clears it.'),
    interactive: bool = typer.Option(False, "--interactive", "-i", help="Run interactive configuration wizard."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Create a new assistant.

    Use --model-role default or fast to follow organization settings. Choose a
    specific model with --connector and --llm. The wizard offers both options.
    If no configuration flags are provided and stdin is a TTY, the wizard runs
    automatically.
    """
    fmt = output or get_output_format()
    _check_choice(model_role, connector, llm, interactive)
    prompt = system_prompt
    if system_prompt_file:
        prompt = system_prompt_file.read_text(encoding="utf-8")

    body: dict = {"name": name, "description": description, "system_prompt": prompt}
    if prompt_template is not None:
        body["prompt_template"] = prompt_template
    if rag_top_k is not None:
        body["RAG_Top_k"] = rag_top_k
    if rag_collections:
        body["RAG_collections"] = rag_collections

    has_config_flags = any(v is not None for v in [connector, llm, prompt_processor, rag_processor, rubric_id, rubric_format, fixed_document, temperature, random_filter, prompt_filters, notepad])
    is_tty = hasattr(sys.stdin, "isatty") and sys.stdin.isatty()

    with get_client() as client:
        if rubric_id:
            client.get(f"/creator/rubrics/{rubric_id}")
        if has_config_flags or model_role or vision or retrieved_images or cited_documents:
            if model_role is None and not (connector and llm):
                defaults = _fetch_defaults(client)
                if connector or llm:
                    # Compatibility for scripts supplying just one half of a named choice.
                    connector = connector or defaults.get("connector")
                    if connector == defaults.get("connector"):
                        llm = llm or defaults.get("llm")
                prompt_processor = prompt_processor or defaults.get("prompt_processor", "simple_augment")
                rag_processor = rag_processor or defaults.get("rag_processor", "no_rag")
            body["metadata"] = _build_metadata(
                connector=connector,
                llm=llm,
                model_role=model_role,
                prompt_processor=prompt_processor or "simple_augment",
                rag_processor=rag_processor or "no_rag",
                vision=vision,
                retrieved_images=retrieved_images,
                cited_documents=cited_documents,
            )
        elif interactive or is_tty:
            # Interactive wizard
            config = _interactive_wizard(client)
            body["metadata"] = _build_metadata(**config)
        # else: no metadata — server will use its defaults

        if any(v is not None for v in [rubric_id, rubric_format, fixed_document, temperature]):
            md = json.loads(body.get("metadata", "{}"))
            md.update({k:v for k,v in {"rubric_id":rubric_id,"rubric_format":rubric_format,"fixed_document":fixed_document,"temperature":temperature}.items() if v is not None})
            body["metadata"] = json.dumps(md)
        if random_filter is not None or prompt_filters is not None or notepad is not None:
            try:
                body["metadata"] = json.dumps(apply_prompt_filter_options(
                    json.loads(body.get("metadata", "{}")), definition=prompt_filters, random_filter=random_filter, notepad=notepad))
            except ValueError as exc:
                raise typer.BadParameter(str(exc)) from exc
        data = client.post("/creator/assistant/create_assistant", json=body)
    print_success(f"Assistant created: {data.get('assistant_id', '')}")
    format_output(data, ASSISTANT_LIST_COLUMNS, fmt)


@app.command("update")
def update_assistant(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    name: Optional[str] = typer.Option(None, "--name", "-n", help="New name."),
    description: Optional[str] = typer.Option(None, "--description", "-d", help="New description."),
    system_prompt: Optional[str] = typer.Option(None, "--system-prompt", "-s", help="New system prompt."),
    model_role: Optional[str] = typer.Option(None, "--model-role", help="Follow the organization's default or fast model."),
    connector: Optional[str] = typer.Option(None, "--connector", help="LLM connector."),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM model name."),
    temperature: Optional[str] = typer.Option(None, "--temperature", callback=_temperature, help="Sampling preset: lowest, standard or high."),
    prompt_processor: Optional[str] = typer.Option(None, "--prompt-processor", help="Prompt processor plugin."),
    rag_processor: Optional[str] = typer.Option(None, "--rag-processor", help="RAG processor plugin."),
    rubric_id: Optional[str] = typer.Option(None, "--rubric-id", help="Accessible rubric ID."),
    rubric_format: Optional[str] = typer.Option(None, "--rubric-format", help="Rubric rendering format."),
    fixed_document: Optional[str] = typer.Option(None, "--fixed-document", help="ID of a library document that every answer receives whole (see 'lamb library items')."),
    no_fixed_document: bool = typer.Option(False, "--no-fixed-document", help="Take out the fixed document."),
    vision: Optional[bool] = typer.Option(None, "--vision/--no-vision", help="Enable/disable vision."),
    retrieved_images: Optional[bool] = typer.Option(None, "--retrieved-images/--no-retrieved-images", help=_RETRIEVED_IMAGES),
    cited_documents: Optional[bool] = typer.Option(None, "--cited-documents/--no-cited-documents", help=_CITED_DOCUMENTS),
    rag_top_k: Optional[int] = typer.Option(None, "--rag-top-k", help="Number of RAG chunks."),
    rag_collections: Optional[str] = typer.Option(
        None, "--rag-collections", help="Comma-separated knowledge base IDs (see 'lamb kb list'); an exact, unambiguous name is resolved to its ID."
    ),
    prompt_template: Optional[str] = typer.Option(None, "--prompt-template", help="Prompt template text."),
    random_filter: Optional[bool] = typer.Option(None, "--random-filter/--no-random-filter", help="Enable/disable random system-prompt integers, fixed at conversation start."),
    notepad: Optional[str] = typer.Option(None, "--notepad", help="Bind a system-prompt page alias to a Notepad ID. Use alias=id or alias=id,other=id."),
    prompt_filters: Optional[str] = typer.Option(None, "--prompt-filters", help='Replace ordered filter definition as JSON {"version":1,"items":[...]}; null clears it.'),
    interactive: bool = typer.Option(False, "--interactive", "-i", help="Run interactive configuration wizard."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Update an existing assistant.

    Use --interactive/-i to re-configure the assistant with the wizard.
    Or pass individual flags to change specific settings.
    """
    fmt = output or get_output_format()
    _check_choice(model_role, connector, llm, interactive)
    if fixed_document is not None and no_fixed_document:
        raise typer.BadParameter("Use either --fixed-document or --no-fixed-document.")
    body: dict = {}
    if name is not None:
        body["name"] = name
    if description is not None:
        body["description"] = description
    if system_prompt is not None:
        body["system_prompt"] = system_prompt
    if prompt_template is not None:
        body["prompt_template"] = prompt_template
    if rag_top_k is not None:
        body["RAG_Top_k"] = rag_top_k
    if rag_collections is not None:
        body["RAG_collections"] = rag_collections

    has_config_flags = any(v is not None for v in [connector, llm, prompt_processor, rag_processor, vision, retrieved_images, cited_documents, rubric_id, rubric_format, fixed_document, temperature, random_filter, prompt_filters, notepad]) or no_fixed_document

    with get_client() as client:
        if rubric_id:
            client.get(f"/creator/rubrics/{rubric_id}")
        current = None
        if has_config_flags or model_role or interactive:
            current = client.get(f"/creator/assistant/get_assistant/{assistant_id}")
            current_md = _saved_metadata(current)
            if interactive:
                changes = json.loads(_build_metadata(**_interactive_wizard(client, current_md)))
            else:
                changes = {key: value for key, value in {
                    "model_role": model_role, "connector": connector, "llm": llm,
                    "prompt_processor": prompt_processor, "rag_processor": rag_processor,
                }.items() if value is not None}
                if vision is not None or retrieved_images is not None or cited_documents is not None:
                    changes["capabilities"] = {key:value for key, value in {
                        "vision": vision, "retrieved_images": retrieved_images, "cited_documents": cited_documents,
                    }.items() if value is not None}
            body["metadata"] = json.dumps(_merge_configuration(current_md, changes))

        if any(v is not None for v in [rubric_id, rubric_format, fixed_document, temperature]) or no_fixed_document:
            md = json.loads(body.get("metadata", "{}"))
            md.update({k:v for k,v in {"rubric_id":rubric_id,"rubric_format":rubric_format,"fixed_document":fixed_document,"temperature":temperature}.items() if v is not None})
            if no_fixed_document:
                md["fixed_document"] = None
            body["metadata"] = json.dumps(md)

        if not body:
            print_error("No fields to update. Provide at least one option.")
            raise typer.Exit(1)

        # The backend requires 'name' on every update; fetch current if not provided.
        if "name" not in body:
            if current is None:
                current = client.get(f"/creator/assistant/get_assistant/{assistant_id}")
            body["name"] = current.get("name", "")

        if random_filter is not None or prompt_filters is not None or notepad is not None:
            # Include the current chain even when the interactive wizard rebuilt metadata.
            md = json.loads(body["metadata"])
            try:
                body["metadata"] = json.dumps(apply_prompt_filter_options(
                    md, definition=prompt_filters, random_filter=random_filter, notepad=notepad))
            except ValueError as exc:
                raise typer.BadParameter(str(exc)) from exc
        data = client.put(f"/creator/assistant/update_assistant/{assistant_id}", json=body)
    if fmt == "json":
        format_output(data, [], "json")
    else:
        print_success(data.get("message", "Assistant updated."))


@app.command("delete")
def delete_assistant(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    confirm: bool = typer.Option(False, "--confirm", "-y", help="Skip confirmation prompt."),
) -> None:
    """Delete an assistant."""
    if not confirm:
        typer.confirm(f"Delete assistant {assistant_id}?", abort=True)
    with get_client() as client:
        data = client.delete(f"/creator/assistant/delete_assistant/{assistant_id}")
    print_success(data.get("message", "Assistant deleted."))


@app.command("publish")
def publish_assistant(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Publish an assistant (make it available to end-users)."""
    with get_client() as client:
        data = client.put(
            f"/creator/assistant/publish/{assistant_id}", json={"publish_status": True}
        )
    if isinstance(data, dict) and data.get("success") is False:
        print_error(data.get("error", "Publication failed"))
        raise typer.Exit(1)
    if (output or get_output_format()) == "json":
        typer.echo(json.dumps({"id": assistant_id, "published": True, "response": data}, default=str))
    else:
        print_success(f"Assistant {assistant_id} published.")


@app.command("unpublish")
def unpublish_assistant(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Unpublish an assistant (hide from end-users)."""
    with get_client() as client:
        data = client.put(
            f"/creator/assistant/publish/{assistant_id}", json={"publish_status": False}
        )
    if isinstance(data, dict) and data.get("success") is False:
        print_error(data.get("error", "Publication failed"))
        raise typer.Exit(1)
    if (output or get_output_format()) == "json":
        typer.echo(json.dumps({"id": assistant_id, "published": False, "response": data}, default=str))
    else:
        print_success(f"Assistant {assistant_id} unpublished.")


@app.command("export")
def export_assistant(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    output_file: Optional[Path] = typer.Option(
        None, "--output-file", "-f", help="Write export to file instead of stdout."
    ),
) -> None:
    """Export an assistant configuration as JSON."""
    with get_client() as client:
        data = client.get(f"/creator/assistant/export/{assistant_id}")

    json_str = json.dumps(data, indent=2, default=str)
    if output_file:
        output_file.write_text(json_str, encoding="utf-8")
        print_success(f"Exported to {output_file}")
    else:
        sys.stdout.write(json_str + "\n")


@app.command("config")
def show_config(
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Show available connectors, models, and processors.

    Queries the server for the current system capabilities and organization
    defaults, so you know what values to use with --connector, --llm, etc.
    """
    fmt = output or get_output_format()
    with get_client() as client:
        capabilities = _fetch_capabilities(client)
        form_defaults = _fetch_defaults(client)
        defaults = {**form_defaults, **capabilities.get("model_defaults", {"connector": "", "llm": ""})}
        configuration = {"capabilities": capabilities, "defaults": defaults, "form_defaults": form_defaults,
                         "global_default_model": capabilities.get("global_default_model", {}),
                         "global_default_available": capabilities.get("global_default_available", False)}

    if fmt == "json":
        from lamb_cli.output import print_json

        print_json(configuration)
        return

    if "model_roles" in capabilities:
        stderr_console.print("\n[bold]Model roles[/bold]")
        for role in ("default", "fast"):
            target = capabilities["model_roles"].get(role)
            label = f"{target['connector']}/{target['llm']}" if target else "unavailable"
            if target and target.get("uses_default"):
                label += " (uses Default)"
            stderr_console.print(f"  {role.title()}: {label}")

    stderr_console.print("\n[bold]Connectors & Models[/bold]")
    for name, models in _named_options(capabilities).items():
        stderr_console.print(f"  [cyan]{name}[/cyan]: {', '.join(models) if models else '(no models)'}")

    stderr_console.print("\n[bold]Prompt Processors[/bold]")
    for pp in capabilities.get("prompt_processors", []):
        stderr_console.print(f"  {pp}")

    stderr_console.print("\n[bold]Prompt Filters[/bold]")
    for item in capabilities.get("prompt_filters", []):
        stderr_console.print(f"  {item['type']}: {item['target']}, {item['run_on']}")

    stderr_console.print("\n[bold]RAG Processors[/bold]")
    for rp in capabilities.get("rag_processors", []):
        stderr_console.print(f"  {rp}")

    if defaults:
        global_default = configuration["global_default_model"]
        stderr_console.print(f"\n[bold]Configured organization default[/bold]: {global_default.get('provider', '')}/{global_default.get('model', '')}")
        if not configuration['global_default_available']:
            stderr_console.print("Not reported available by current discovery; this does not establish provider reachability.")
        stderr_console.print("\n[bold]New-assistant form defaults[/bold]")
        for key in ("connector", "llm", "prompt_processor", "rag_processor"):
            val = defaults.get(key, "")
            if val:
                stderr_console.print(f"  {key}: {val}")
    stderr_console.print("")


@app.command("preview-filters")
def preview_filters(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Preview one sample system prompt without saving values or calling a model."""
    with get_client() as client:
        current = client.get(f"/creator/assistant/get_assistant/{assistant_id}")
        md = current.get("metadata") or current.get("api_callback") or {}
        md = json.loads(md) if isinstance(md, str) else md
        data = client.post("/creator/assistant/prompt-filters/preview", json={
            "system_prompt": current.get("system_prompt", ""), "metadata": md})
    fields = [("system_prompt", "Sample system prompt")]
    if isinstance(data, dict) and data.get("assigned_pages"):
        fields.append(("assigned_pages", "Assigned pages"))
    format_output(data, [], output or get_output_format(), detail_fields=fields)


@app.command("move")
def show_move(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Show what it uses from the old KB Server or as a single file, and the state of the copies."""
    fmt = output or get_output_format()
    with get_client() as client:
        data = client.get(f"/creator/assistant/{assistant_id}/move")
    if fmt != "json" and not data["legacy"]:
        print_success("Nothing to move." + (" It can go back to its old material." if data["can_go_back"] else ""))
        return
    moves.show(data, fmt)


@app.command("move-prepare")
def prepare_move(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    wait: bool = typer.Option(False, "--wait", help="Wait until the new knowledge bases are ready."),
    timeout: float = typer.Option(600, "--timeout", help="Seconds to copy and wait."),
    output: str = typer.Option(None, "-o", "--output", help="Output format: table, json, plain."),
) -> None:
    """Copy its material to a library and build new knowledge bases. Nothing changes for its students."""
    route = f"/creator/assistant/{assistant_id}/move"
    with get_client(timeout=180.0) as client:
        moves.show(moves.prepare(client, route + "/prepare", route, wait, timeout), output or get_output_format())


@app.command("move-switch")
def switch_move(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    accept_missing: bool = typer.Option(False, "--accept-missing", help="Leave out the files that could not be moved."),
    confirm: bool = typer.Option(False, "--confirm", "-y", help="Skip confirmation prompt."),
) -> None:
    """The same assistant searches the new knowledge bases from now on."""
    if not confirm:
        typer.confirm(f"Change assistant {assistant_id} to its new knowledge bases, also for its students?", abort=True)
    with get_client() as client:
        client.post(f"/creator/assistant/{assistant_id}/move/switch", json={"accept_missing": accept_missing})
    print_success(f"Assistant {assistant_id} uses its new knowledge bases. 'move-back' undoes this.")


@app.command("move-back")
def undo_move(
    assistant_id: str = typer.Argument(..., help="Assistant ID."),
    confirm: bool = typer.Option(False, "--confirm", "-y", help="Skip confirmation prompt."),
) -> None:
    """Use its old material again."""
    if not confirm:
        typer.confirm(f"Change assistant {assistant_id} back to its old material?", abort=True)
    with get_client() as client:
        client.post(f"/creator/assistant/{assistant_id}/move/back", json={})
    print_success(f"Assistant {assistant_id} uses its old material again.")
