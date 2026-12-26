"""What LAMB can do with a Library.

The Creator routes authenticate, check access to the Library and apply the
organization's plugin policy before they call these. Each call opens its own
session and blocks, so an async caller runs it in a thread.
"""

import asyncio
import json
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO

from fastapi import HTTPException
from fastapi.responses import FileResponse, Response
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from lamb.knowledge.embeddings import EmbeddingError as ProviderError
from lamb.knowledge.operations import document_changed
from lamb.library.database.connection import get_session_direct
from lamb.library.database.models import ContentItem, DocumentSummary, FileCleanup
from lamb.library import figure_descriptions, summaries
from lamb.library.plugins.base import PluginRegistry
from lamb.library.services import (
    content_service,
    export_service,
    import_service,
    library_service,
    uploads,
)
from lamb.library.services.file_cleanup import CleanupConflict
from lamb.library.settings import MAX_UPLOAD_SIZE_BYTES, MAX_ZIP_IMPORT_SIZE_BYTES

MAX_TITLE = 500


def _missing(what: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{what} not found.")


def _too_large(what: str, limit: int) -> HTTPException:
    return HTTPException(status_code=413, detail=f"{what} exceeds the maximum size ({limit // (1024 * 1024)} MB).")


def _parsed(value: str | None) -> Any:
    return json.loads(value) if value else None


# --- Libraries ---


def create_library(library_id: str, organization_id: str, name: str, import_config: dict | None = None) -> dict:
    with get_session_direct() as db:
        try:
            library_service.create_library(db, library_id, organization_id, name, import_config)
        except CleanupConflict as exc:
            raise HTTPException(status_code=409, detail="File cleanup pending.") from exc
        except IntegrityError as exc:
            raise HTTPException(
                status_code=409, detail="Library already exists or name is taken in this organization.") from exc
        return library_service.get_library_with_item_count(db, library_id)


def get_library(library_id: str) -> dict:
    with get_session_direct() as db:
        found = library_service.get_library_with_item_count(db, library_id)
    if found is None:
        raise _missing("Library")
    return found


def delete_library(library_id: str) -> dict:
    """Remove access at once and return a durable cleanup ticket."""
    with get_session_direct() as db:
        try:
            receipt = library_service.delete_library(db, library_id)
        except CleanupConflict as exc:
            raise HTTPException(status_code=409, detail="Check the library storage location.") from exc
    if receipt is None:
        raise _missing("Library")
    return receipt.response()


def cleanup_status(ticket: str) -> dict[str, str]:
    """Expose the outcome only. Completed receipts expire after one hour."""
    with get_session_direct() as db:
        job = db.get(FileCleanup, ticket)
        if job is None:
            raise HTTPException(status_code=404, detail="Unknown or expired file cleanup receipt.")
        if job.completed_at is not None:
            return {"status": "complete"}
        return {"status": "retrying" if job.attempts else "pending"}


def get_import_config(library_id: str) -> dict:
    return {"library_id": library_id, "import_config": get_library(library_id)["import_config"] or {}}


def update_import_config(library_id: str, import_config: dict) -> dict:
    with get_session_direct() as db:
        if library_service.update_import_config(db, library_id, import_config) is None:
            raise _missing("Library")
    return {
        **get_import_config(library_id),
        "warning": "This change only affects content imported from now on. "
                   "Existing content will not be re-processed.",
    }


# --- Imports ---


def list_plugins() -> dict:
    get_session_direct().close()  # Without its storage the Library has nothing to offer.
    return {"plugins": PluginRegistry.list_plugins()}


def _plugin(name: str, source_type: str, source: str):
    plugin = PluginRegistry.get_plugin(name)
    if plugin is None:
        raise HTTPException(status_code=400, detail=f"Import plugin '{name}' not found or disabled.")
    if source_type not in plugin.supported_source_types:
        raise HTTPException(status_code=400, detail=f"Plugin '{name}' does not support {source}.")
    return plugin


def _queue(library_id: str, title: str, plugin_name: str, source_type: str, **source: Any) -> dict:
    if not title or len(title) > MAX_TITLE:
        raise HTTPException(status_code=422, detail=f"Use a title of 1 to {MAX_TITLE} characters.")
    with get_session_direct() as db:
        library = library_service.get_library(db, library_id)
        if library is None:
            raise _missing("Library")
        queued = import_service.queue_import(
            db, library_id, library.organization_id, title, plugin_name, source_type, **source)
        item = db.get(ContentItem, queued["item_id"])
        ready = item is not None and item.status == "ready"
        return {**queued, "title": item.title if item else title, "status": "ready" if ready else "processing"}


def converter(filename: str | None) -> str:
    """The plugin for a file when nobody names one: text is read as it is, every other kind is converted."""
    plain = PluginRegistry.get_plugin("simple_import")
    extension = Path(filename or "").suffix.lower().lstrip(".")
    return "simple_import" if plain and extension in plain.supported_file_types else "markitdown_import"


def import_file(library_id: str, stream: BinaryIO, filename: str | None, content_type: str | None,
                plugin_name: str, title: str, plugin_params: dict | None = None,
                source_url: str | None = None) -> dict:
    """Keep the upload and queue it. The worker converts it and publishes the result."""
    get_library(library_id)
    plugin = _plugin(plugin_name, "file", "file uploads")
    extension = Path(filename or "").suffix.lower().lstrip(".")
    if plugin.supported_file_types and extension not in plugin.supported_file_types:
        raise HTTPException(
            status_code=400,
            detail=f"Plugin '{plugin_name}' does not support .{extension} files. "
                   f"Supported: {', '.join(sorted(plugin.supported_file_types))}",
        )
    try:
        path, digest = uploads.save(stream, filename, MAX_UPLOAD_SIZE_BYTES)
    except uploads.TooLarge as exc:
        raise _too_large("File", MAX_UPLOAD_SIZE_BYTES) from exc
    try:
        result = _queue(library_id, title, plugin_name, "file", file_path=str(path),
                        original_filename=filename or "unnamed", content_type=content_type, url=source_url,
                        file_size=path.stat().st_size, plugin_params=plugin_params, content_sha256=digest)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    if result["already_present"]:
        path.unlink(missing_ok=True)
    return result


def import_url(library_id: str, url: str, plugin_name: str, title: str, plugin_params: dict | None = None) -> dict:
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="URL must start with http:// or https://")
    _plugin(plugin_name, "url", "URL imports")
    return _queue(library_id, title, plugin_name, "url", url=url, plugin_params=plugin_params)


def import_youtube(library_id: str, video_url: str, plugin_name: str, title: str, language: str = "en",
                   plugin_params: dict | None = None) -> dict:
    if "youtube.com" not in video_url and "youtu.be" not in video_url:
        raise HTTPException(status_code=422, detail="URL must be a YouTube link.")
    _plugin(plugin_name, "youtube", "YouTube imports")
    return _queue(library_id, title, plugin_name, "youtube", url=video_url,
                  plugin_params={**(plugin_params or {}), "language": language})


# --- Items ---


def _summary(item: ContentItem) -> dict:
    return {**{name: getattr(item, name) for name in (
        "id", "title", "source_type", "original_filename", "content_type", "file_size",
        "import_plugin", "status", "page_count", "image_count", "created_at", "updated_at")},
        "problem": _problem(item)}


def _problem(item: ContentItem) -> str | None:
    """Why an import failed, as a word that Creator can translate."""
    if item.status != "failed":
        return None
    stats = _parsed(item.processing_stats) or {}
    return stats.get("problem") or ("timeout" if stats.get("timed_out") else "other")


def _item(db, library_id: str, item_id: str) -> ContentItem:
    item = content_service.get_content_item(db, item_id)
    if item is None or item.library_id != library_id:
        raise _missing("Item")
    return item


def list_items(library_id: str, limit: int = 20, offset: int = 0, status: str | None = None) -> dict:
    with get_session_direct() as db:
        if library_service.get_library(db, library_id) is None:
            raise _missing("Library")
        items, total = content_service.list_content_items(db, library_id, limit, offset, status)
        return {"items": [_summary(item) for item in items], "total": total}


def item_ids(library_id: str) -> list[str]:
    with get_session_direct() as db:
        return list(db.scalars(select(ContentItem.id).where(ContentItem.library_id == library_id)))


def get_item(library_id: str, item_id: str) -> dict:
    with get_session_direct() as db:
        item = _item(db, library_id, item_id)
        return {
            **_summary(item),
            "source_url": item.source_url,
            "import_params": _parsed(item.import_params),
            "metadata": _titled(_parsed(item.metadata_), item.title),
            "processing_stats": _parsed(item.processing_stats),
            "error_message": item.error_message,
            "permalink_base": item.permalink_base,
            "summary": summaries.view(db.get(DocumentSummary, item_id)),
        }


def _titled(metadata: dict | None, title: str) -> dict | None:
    """The metadata of the import, with the title as a teacher corrected it."""
    return {**metadata, "title": title} if metadata else metadata


def get_item_status(library_id: str, item_id: str) -> dict:
    with get_session_direct() as db:
        item = _item(db, library_id, item_id)
        return {"item_id": item.id, "status": item.status, "problem": _problem(item),
                "error_message": item.error_message,
                "processing_stats": _parsed(item.processing_stats)}


def list_figures(library_id: str, item_id: str) -> dict:
    with get_session_direct() as db:
        organization = _item(db, library_id, item_id).organization_id
    return {"figures": content_service.list_figures(organization, library_id, item_id),
            "service": figure_descriptions.service_of(organization)}


async def describe_figure(library_id: str, item_id: str, name: str) -> dict:
    """A description to read before saving it with ``correct_item``. Nothing changes here."""
    def look() -> tuple[str, str]:
        with get_session_direct() as db:
            item = _item(db, library_id, item_id)
            return item.organization_id, item.title

    organization, title = await asyncio.to_thread(look)
    try:
        return {"name": name, "description": await figure_descriptions.suggest(organization, library_id, item_id, title, name)}
    except ProviderError as error:
        # A word that Creator translates. The text of the provider could hold private data.
        raise HTTPException(status_code=503 if error.retry else 422, detail=error.problem) from error


def correct_item(library_id: str, item_id: str, title: str | None = None,
                 figures: dict[str, str | None] | None = None, summary: str | None = None) -> dict:
    """Save what a teacher corrects. The Knowledge Bases with this document prepare it again.

    An empty description leaves the figure out of what an assistant reads. ``None`` brings back
    the one of the import.
    """
    if title is not None:
        title = " ".join(title.split())
        if not title or len(title) > MAX_TITLE:
            raise HTTPException(status_code=422, detail=f"Use a title of 1 to {MAX_TITLE} characters.")
    figures = {name: value if value is None else content_service.figure_text(value)
               for name, value in (figures or {}).items()}
    longest = content_service.MAX_FIGURE_DESCRIPTION
    if any(len(value or "") > longest for value in figures.values()):
        raise HTTPException(status_code=422, detail=f"Describe a figure in at most {longest} characters.")
    if summary is not None:
        summary = summary.strip()
        if len(summary) > summaries.MAX_SUMMARY:
            raise HTTPException(status_code=422, detail=f"Use a summary of at most {summaries.MAX_SUMMARY} characters.")
    if title is None and not figures and summary is None:
        raise HTTPException(status_code=422, detail="Nothing to correct.")
    with get_session_direct() as db:
        # Two corrections at once must not lose one of them.
        db.execute(text("BEGIN IMMEDIATE"))
        item = _item(db, library_id, item_id)
        changed = bool(figures) or title not in (None, item.title)
        if title is not None:
            item.title = title
        if figures:
            where = (item.organization_id, library_id, item_id)
            known = {figure["name"] for figure in content_service.list_figures(*where)}
            if unknown := sorted(set(figures) - known):
                raise HTTPException(status_code=404, detail=f"This document has no figure {unknown[0]}.")
            base = content_service.get_item_base_path(*where)
            kept = {**content_service.read_corrections(base), **figures}
            content_service.write_corrections(base, {name: value for name, value in kept.items() if value is not None})
        if summary is not None:
            summaries.write(db, item_id, summary)
        if changed:
            document_changed(db, item_id)
        db.commit()
    return get_item(library_id, item_id)


def summarize(library_id: str, item_id: str) -> dict:
    summaries.again(library_id, item_id)
    return get_item(library_id, item_id)


def delete_item(library_id: str, item_id: str) -> dict:
    """Complete small removals promptly and queue larger ones."""
    with get_session_direct() as db:
        try:
            receipt = content_service.delete_content_item(db, None, library_id, item_id)
        except CleanupConflict as exc:
            raise HTTPException(status_code=409, detail="Check the item storage location.") from exc
    if receipt is None:
        raise _missing("Item")
    return receipt.response()


def _file(path: Path, **options: Any) -> FileResponse:
    # Imported files never run as a page of LAMB, whatever their type.
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"}, **options)


def read(library_id: str, item_id: str, subpath: str) -> dict | Response:
    """Everything a permalink can name. ``subpath`` follows the item, as in ``content/full.md``."""
    with get_session_direct() as db:
        item = _item(db, library_id, item_id)
        organization, title = item.organization_id, item.title
    where = (organization, library_id, item_id)
    folder, _, name = subpath.rpartition("/")

    if subpath in ("content", "content/full.md"):
        found = content_service.read_full_markdown(*where)
    elif folder == "content/pages":
        found = content_service.read_page_markdown(*where, name)
    elif subpath in ("content/pages", "content/images"):
        kind = subpath.rpartition("/")[2]
        found = (content_service.list_pages if kind == "pages" else content_service.list_images)(*where)
        return {kind: found, "count": len(found)}
    elif folder == "content/images":
        path = content_service.get_image_path(*where, name)
        if path is None:
            raise _missing("Image")
        return _file(path)
    elif folder == "original":
        path = content_service.get_original_path(*where, name)
        if path is None:
            raise _missing("Original file")
        return _file(path, filename=name)
    elif subpath in ("metadata", "source_ref"):
        reader = content_service.read_metadata_json if subpath == "metadata" else content_service.read_source_ref
        found = reader(*where)
        if found is None:
            raise _missing("Metadata" if subpath == "metadata" else "Source reference")
        return _titled(found, title) if subpath == "metadata" else found
    else:
        raise _missing("Content")
    if found is None:
        raise _missing("Content")
    return Response(found, media_type="text/markdown")


# --- Whole libraries as ZIP files ---


def export_library(library_id: str) -> BytesIO:
    with get_session_direct() as db:
        library = library_service.get_library(db, library_id)
        if library is None:
            raise _missing("Library")
        return export_service.export_library_zip(
            db, library_id, library.organization_id, library.name, _parsed(library.import_config))


def import_library(organization_id: str, stream: BinaryIO, filename: str | None) -> dict:
    """Restore the converted content with new IDs. No plugin runs again."""
    if not (filename or "").lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="File must be a .zip archive.")
    data = stream.read(MAX_ZIP_IMPORT_SIZE_BYTES + 1)
    if len(data) > MAX_ZIP_IMPORT_SIZE_BYTES:
        raise _too_large("ZIP file", MAX_ZIP_IMPORT_SIZE_BYTES)
    if not data:
        raise HTTPException(status_code=400, detail="Empty file.")
    with get_session_direct() as db:
        try:
            return export_service.import_library_zip(db, data, organization_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except IntegrityError as exc:
            raise HTTPException(
                status_code=409, detail="A library with this name already exists in the organization.") from exc
