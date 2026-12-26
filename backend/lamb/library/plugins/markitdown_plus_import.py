"""The name under which most documents were imported before 1.0. It reads them as ``markitdown_import`` does.

Organizations allow it by this name and imported documents record it.
"""

from lamb.library.plugins.base import PluginRegistry
from lamb.library.plugins.markitdown_import import MarkItDownImportPlugin


@PluginRegistry.register
class MarkItDownPlusPlugin(MarkItDownImportPlugin):
    name = "markitdown_plus_import"
    description = "Convert documents to Markdown. A PDF keeps its pages, tables and figures."
    supported_file_types = MarkItDownImportPlugin.supported_file_types - {"txt", "md"}
