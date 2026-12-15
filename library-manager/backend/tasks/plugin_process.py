"""Run one registered plugin. The worker alone can publish a staged result."""

import importlib
import json
import sys
from pathlib import Path

from plugins.base import PluginRegistry
from services.content_service import write_structured_content


def convert(request: dict) -> None:
    # The parent selects the module from its own registry. No plugin path is
    # read from a request, job parameter or uploaded file.
    importlib.import_module(request["module"])
    plugin = PluginRegistry.get_plugin(request["plugin"])
    if plugin is None:
        raise RuntimeError("Import plugin is unavailable")
    params = PluginRegistry.sanitize_params(plugin.name, request["params"])
    result = plugin.import_content(request["source"], api_keys=request["api_keys"], **params)
    filename = request["filename"]
    file = request["file"]
    if file and filename:
        result.source_ref["original_filename"] = filename
        if "original_filename" in result.metadata:
            result.metadata["original_filename"] = filename

    stage = Path(request["stage"])
    write_structured_content(
        item_id=request["item"],
        library_id=request["library"],
        organization_id=request["organization"],
        title=request["title"],
        full_text=result.full_text,
        pages=result.pages,
        images=result.images,
        item_metadata=result.metadata,
        source_ref=result.source_ref,
        original_file_path=Path(file) if file else None,
        original_filename=filename,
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


if __name__ == "__main__":
    convert(json.load(sys.stdin.buffer))
