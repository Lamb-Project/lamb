"""Import plugins. Each converts one kind of source to the Library's common format."""
import importlib
import logging

logger = logging.getLogger(__name__)

MODULES = ("simple_import", "markitdown_import", "markitdown_plus_import",
           "url_import", "youtube_transcript_import")


def discover() -> None:
    """A plugin with a missing dependency disables itself, not the Library."""
    for name in MODULES:
        try:
            importlib.import_module(f"{__name__}.{name}")
        except Exception:
            logger.warning("Import plugin %s could not be loaded", name, exc_info=True)
