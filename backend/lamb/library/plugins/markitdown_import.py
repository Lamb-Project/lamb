"""Import plugin for office and document formats.

A PDF keeps its pages, tables, figures and links. See ``pdf.py``. The
``markitdown`` library converts the other formats. No model is called. A
teacher can ask one to describe the figures later: ``figure_descriptions.py``.
"""

import logging
import re
from pathlib import Path
from typing import Any

from lamb.library.plugins.base import (
    ExtractedImage,
    ImportResult,
    LibraryImportPlugin,
    PageContent,
    PluginParameter,
    PluginRegistry,
)
from lamb.library.plugins.pdf import read_pdf

logger = logging.getLogger(__name__)


@PluginRegistry.register
class MarkItDownImportPlugin(LibraryImportPlugin):
    """Convert document files to Markdown via MarkItDown."""

    name = "markitdown_import"
    description = (
        "Convert documents (PDF, DOCX, PPTX, XLSX, etc.) to Markdown "
        "using MarkItDown."
    )
    supported_source_types = {"file"}
    supported_file_types = {
        "pdf", "pptx", "docx", "xlsx", "xls",
        "html", "csv", "json",
        "xml", "zip", "epub", "txt", "md",
    }
    required_keys: list[str] = []

    def import_content(
        self,
        source_path: str,
        *,
        api_keys: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ImportResult:
        """Convert a document file to Markdown.

        Args:
            source_path: Path to the uploaded file.
            api_keys: Not used by this plugin.
            **kwargs: Optional ``description`` and ``citation`` strings.

        Returns:
            ImportResult with the converted Markdown as ``full_text``.

        Raises:
            FileNotFoundError: If the source file does not exist.
            SourceProblem: If a PDF is damaged, protected or has no text.
            RuntimeError: If MarkItDown conversion fails.
        """
        path = Path(source_path)
        if not path.is_file():
            raise FileNotFoundError(f"Source file not found: {source_path}")

        self.report_progress(kwargs, 0, 3, "Converting to Markdown...")
        content, pages, images, details = read_document(path)
        if not content.strip():
            logger.warning("MarkItDown produced empty content")
            content = f"*(No extractable text found in {path.name})*"

        self.report_progress(kwargs, 1, 3, "Building metadata...")

        stat = path.stat()
        metadata = {
            "original_filename": path.name,
            "content_type": _guess_mime(path.suffix),
            "file_size": stat.st_size,
            "character_count": len(content),
            "import_plugin": self.name,
            **details,
        }

        if kwargs.get("description"):
            metadata["description"] = kwargs["description"]
        if kwargs.get("citation"):
            metadata["citation"] = kwargs["citation"]

        source_ref = {
            "type": "file",
            "original_filename": path.name,
            "content_type": metadata["content_type"],
        }

        self.report_progress(kwargs, 2, 3, "Import complete.")

        return ImportResult(
            full_text=content,
            pages=pages,
            images=images,
            metadata=metadata,
            source_ref=source_ref,
        )

    def get_parameters(self) -> list[PluginParameter]:
        """Return configurable parameters.

        Returns:
            Parameter descriptors for optional description and citation.
        """
        return [
            PluginParameter(
                name="description",
                type="string",
                description="Optional description of the document.",
                advanced=True,
            ),
            PluginParameter(
                name="citation",
                type="string",
                description="Optional citation reference.",
                advanced=True,
            ),
        ]


def read_document(path: Path) -> tuple[str, list[PageContent], list[ExtractedImage], dict[str, Any]]:
    """Convert a file to markdown. Return its text, pages, images and what to record about them."""
    if path.suffix.lower() == ".pdf":
        found = read_pdf(path)
        details = {"page_count": len(found.pages), "image_count": len(found.images), "table_count": found.tables}
        if found.without_text:
            details["pages_without_text"] = found.without_text
        return found.full_text, found.pages, found.images, details

    from markitdown import MarkItDown  # noqa: PLC0415

    try:
        content = MarkItDown().convert(str(path)).text_content or ""
    except Exception as exc:
        raise RuntimeError(f"MarkItDown conversion failed for {path.name}: {exc}") from exc
    pages = _slides(content) if path.suffix.lower() == ".pptx" else []
    return content, pages, [], {"page_count": len(pages)} if pages else {}


def _slides(content: str) -> list[PageContent]:
    """MarkItDown writes the number of each slide in a comment. The text before the first has none."""
    parts = re.split(r"<!-- Slide number: (\d+) -->", content)
    return [PageContent(page_number=int(number), text=text.strip())
            for number, text in zip(parts[1::2], parts[2::2], strict=True)]


def _guess_mime(ext: str) -> str:
    """Map a file extension to a plausible MIME type.

    Args:
        ext: File extension including the dot.

    Returns:
        MIME type string.
    """
    mapping = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel",
        ".html": "text/html",
        ".csv": "text/csv",
        ".json": "application/json",
        ".xml": "application/xml",
        ".zip": "application/zip",
        ".epub": "application/epub+zip",
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
    }
    return mapping.get(ext.lower(), "application/octet-stream")
