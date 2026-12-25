"""The document import of ``markitdown_import``, plus descriptions of the figures in a PDF.

With ``image_descriptions="llm"`` each figure is sent to OpenAI Vision, with the
organization's key. In the other modes nothing leaves LAMB.
"""

import base64
import logging
import time
from pathlib import Path
from typing import Any

from lamb.library.plugins.base import (
    ImportResult,
    LibraryImportPlugin,
    PluginParameter,
    PluginRegistry,
)
from lamb.library.plugins.markitdown_import import read_document

logger = logging.getLogger(__name__)


@PluginRegistry.register
class MarkItDownPlusPlugin(LibraryImportPlugin):
    """Enhanced document import with image extraction and page awareness."""

    name = "markitdown_plus_import"
    description = (
        "Convert documents to Markdown with image extraction and "
        "optional LLM-generated image descriptions."
    )
    supported_source_types = {"file"}
    supported_file_types = {
        "pdf", "pptx", "docx", "xlsx", "xls",
        "html", "csv", "json",
        "xml", "zip", "epub",
    }
    required_keys = ["openai_vision"]

    def import_content(
        self,
        source_path: str,
        *,
        api_keys: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ImportResult:
        """Convert a document to structured markdown with images and pages.

        Args:
            source_path: Path to the uploaded file.
            api_keys: May contain ``openai_vision`` key for LLM descriptions.
            **kwargs: Plugin parameters including ``image_descriptions``.

        Returns:
            ImportResult with full text, pages, images, and metadata.
        """
        path = Path(source_path)
        if not path.is_file():
            raise FileNotFoundError(f"Source file not found: {source_path}")

        image_mode = kwargs.get("image_descriptions", "none")
        total_steps = 4
        self.report_progress(kwargs, 0, total_steps, "Converting to Markdown...")
        content, pages, images, details = read_document(path)

        self.report_progress(kwargs, 1, total_steps, "Describing images...")
        stats: dict[str, Any] = {"images_with_llm_descriptions": 0, "llm_calls": []}
        for image in images:
            # The document's own caption stays when there is no better description.
            described = _describe_image(
                image.data, image.filename, Path(image.filename).suffix, image_mode, api_keys or {}, stats)
            if described and (image_mode == "llm" or not image.description):
                image.description = described

        self.report_progress(kwargs, 3, total_steps, "Building metadata...")

        stat = path.stat()
        metadata = {
            "original_filename": path.name,
            "content_type": _guess_mime(path.suffix),
            "file_size": stat.st_size,
            "character_count": len(content),
            "import_plugin": self.name,
            "image_descriptions_mode": image_mode,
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

        self.report_progress(kwargs, 4, total_steps, "Import complete.")

        return ImportResult(
            full_text=content,
            pages=pages,
            images=images,
            metadata=metadata,
            source_ref=source_ref,
        )

    def get_parameters(self) -> list[PluginParameter]:
        """Return configurable parameters for this plugin.

        Returns:
            Parameter descriptors.
        """
        return [
            PluginParameter(
                name="image_descriptions",
                type="enum",
                description=(
                    "The figures of a PDF are always kept. 'none' and 'basic' use the caption "
                    "in the document, 'llm' sends each figure to OpenAI Vision for a description."
                ),
                default="none",
                choices=["none", "basic", "llm"],
            ),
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


def _describe_image(
    img_data: bytes,
    filename: str,
    image_ext: str,
    mode: str,
    api_keys: dict[str, str],
    stats: dict[str, Any],
) -> str | None:
    """Generate a description for an extracted image.

    Args:
        img_data: Raw image bytes.
        filename: Image filename for basic descriptions.
        image_ext: Image file extension (e.g. ``"png"``, ``"jpeg"``).
        mode: ``"basic"`` or ``"llm"``.
        api_keys: API keys dict.
        stats: Mutable stats dict.

    Returns:
        Description string, or ``None`` if unavailable.
    """
    if mode == "basic":
        return f"Image: {filename}"

    if mode != "llm":
        return None

    openai_key = api_keys.get("openai_vision")
    if not openai_key:
        logger.warning("LLM image description requested but no openai_vision key.")
        return None

    try:
        from openai import OpenAI  # noqa: PLC0415

        client = OpenAI(api_key=openai_key)
        b64 = base64.b64encode(img_data).decode("utf-8")
        mime_type = _image_mime(image_ext)

        t0 = time.monotonic()
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Describe this image concisely in one or two "
                            "sentences for use as alt-text in a document."
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime_type};base64,{b64}"},
                    },
                ],
            }],
            max_tokens=200,
        )
        duration_ms = int((time.monotonic() - t0) * 1000)

        description = response.choices[0].message.content.strip()
        stats["images_with_llm_descriptions"] = (
            stats.get("images_with_llm_descriptions", 0) + 1
        )
        stats["llm_calls"].append({
            "image": filename,
            "duration_ms": duration_ms,
            "success": True,
            "tokens_used": getattr(response.usage, "total_tokens", None),
        })
        return description

    except Exception as exc:
        logger.warning("LLM image description failed for %s: %s", filename, exc)
        stats["llm_calls"].append({
            "image": filename,
            "duration_ms": 0,
            "success": False,
            "error": str(exc)[:200],
        })
        return None


def _image_mime(ext: str) -> str:
    """Map an image file extension to its MIME type.

    Args:
        ext: Image extension without dot (e.g. ``"png"``, ``"jpeg"``).

    Returns:
        MIME type string.
    """
    mapping = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "bmp": "image/bmp",
        "webp": "image/webp",
        "tiff": "image/tiff",
        "svg": "image/svg+xml",
    }
    return mapping.get(ext.lower().lstrip("."), "image/png")


def _guess_mime(ext: str) -> str:
    """Map file extension to MIME type."""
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
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
    }
    return mapping.get(ext.lower(), "application/octet-stream")
