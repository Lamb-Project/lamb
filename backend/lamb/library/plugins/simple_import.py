"""Simple import plugin for plain-text documents.

Reads ``.txt``, ``.md`` and ``.html`` files as they are, and writes subtitle
files (``.srt``, ``.vtt``) as a transcript with times.
"""

import codecs
import logging
from pathlib import Path
from typing import Any

from lamb.library.plugins.base import (
    ImportResult,
    LibraryImportPlugin,
    PluginParameter,
    PluginRegistry,
    SourceProblem,
)
from lamb.library.plugins.subtitles import cues, transcript

logger = logging.getLogger(__name__)


@PluginRegistry.register
class SimpleImportPlugin(LibraryImportPlugin):
    """Import plain text, Markdown, HTML and subtitle files."""

    name = "simple_import"
    description = "Import plain text files (.txt, .md, .html) as-is, and subtitles (.srt, .vtt) as a transcript."
    supported_source_types = {"file"}
    supported_file_types = {"txt", "md", "html", "htm", "srt", "vtt"}
    required_keys: list[str] = []

    def import_content(
        self,
        source_path: str,
        *,
        api_keys: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ImportResult:
        """Read a text file and return its contents as markdown.

        Args:
            source_path: Path to the uploaded file.
            api_keys: Not used by this plugin.
            **kwargs: Ignored.

        Returns:
            ImportResult with the file content as ``full_text``.

        Raises:
            FileNotFoundError: If the source file does not exist.
            SourceProblem: If the file is not text, or has no subtitles in it.
        """
        path = Path(source_path)
        if not path.is_file():
            raise FileNotFoundError(f"Source file not found: {source_path}")

        self.report_progress(kwargs, 0, 2, "Reading file...")

        content = _text(path.read_bytes())
        if path.suffix.lower() in (".srt", ".vtt"):
            found = cues(content)
            if not found:
                raise SourceProblem("damaged")
            content = transcript(path.stem, found)

        self.report_progress(kwargs, 1, 2, "Building metadata...")

        metadata = {
            "original_filename": path.name,
            "content_type": _mime_for_extension(path.suffix),
            "file_size": path.stat().st_size,
            "character_count": len(content),
        }

        source_ref = {
            "type": "file",
            "original_filename": path.name,
            "content_type": metadata["content_type"],
        }

        self.report_progress(kwargs, 2, 2, "Import complete.")

        return ImportResult(
            full_text=content,
            pages=[],
            images=[],
            metadata=metadata,
            source_ref=source_ref,
        )

    def get_parameters(self) -> list[PluginParameter]:
        """This plugin has no configurable parameters.

        Returns:
            An empty list.
        """
        return []


def _text(data: bytes) -> str:
    """UTF-8, or what older Windows programs save. A file with zero bytes is not text."""
    try:
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return data.decode("utf-16")
        if b"\0" in data:
            raise SourceProblem("damaged")
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("cp1252")
    except UnicodeDecodeError:
        raise SourceProblem("damaged") from None


def _mime_for_extension(ext: str) -> str:
    """Map a file extension to its MIME type.

    Args:
        ext: File extension including the dot (e.g. ``".md"``).

    Returns:
        The corresponding MIME type string.
    """
    mapping = {
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".html": "text/html",
        ".htm": "text/html",
        ".srt": "application/x-subrip",
        ".vtt": "text/vtt",
    }
    return mapping.get(ext.lower(), "text/plain")
