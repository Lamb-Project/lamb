"""Convert one document. LAMB alone decides whether the result reaches the Library."""

import importlib
import json
import os
import sys
from pathlib import Path


def give_up_privileges(user: int | None) -> None:
    """Before the document is opened: from here on LAMB's files and environment are out of reach."""
    if user is None:
        return
    os.setgroups([])
    os.setgid(user)
    os.setuid(user)


def convert(request: dict, plugin, params: dict, write) -> None:
    result = plugin.import_content(request["source"], api_keys=request["api_keys"], **params)
    filename = request["filename"]
    if request["file"] and filename:
        result.source_ref["original_filename"] = filename
        if "original_filename" in result.metadata:
            result.metadata["original_filename"] = filename

    stage = Path(request["stage"])
    write(
        item_id=request["item"],
        library_id=request["library"],
        organization_id=request["organization"],
        title=request["title"],
        full_text=result.full_text,
        pages=result.pages,
        images=result.images,
        item_metadata=result.metadata,
        source_ref=result.source_ref,
        original_filename=filename if request["file"] else None,
        destination=stage / "item",
    )
    # Images and document bodies stay on disk. Only the image descriptions
    # and page count are missing from the usual metadata file.
    summary = {
        "page_count": len(result.pages),
        "images": [
            {"description": image.description, "page": image.page_number} for image in result.images
        ],
    }
    (stage / "summary.json").write_text(json.dumps(summary), encoding="utf-8")


def main() -> None:
    request = json.load(sys.stdin.buffer)
    # LAMB's own code can be unreadable afterwards (an image built from a private
    # checkout), so load it first. LAMB selects the module from its own registry.
    # No plugin path is read from a request, job parameter or uploaded file.
    from lamb.library.plugins.base import SOURCE_PROBLEMS, PluginRegistry, SourceProblem
    from lamb.library.services.item_writer import write_structured_content

    importlib.import_module(request["module"])
    plugin = PluginRegistry.get_plugin(request["plugin"])
    if plugin is None:
        raise RuntimeError("Import plugin is unavailable")
    params = PluginRegistry.sanitize_params(plugin.name, request["params"])
    give_up_privileges(request["user"])
    try:
        convert(request, plugin, params, write_structured_content)
    except SourceProblem as problem:
        sys.exit(SOURCE_PROBLEMS[problem.code][0])


if __name__ == "__main__":
    main()
