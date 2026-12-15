"""The organization's Ollama context windows, keyed by complete model ID."""
from typing import Annotated

from pydantic import Field

DEFAULT_WINDOW = 4096
MAX_WINDOW = 2**31 - 1
Windows = dict[Annotated[str, Field(pattern=r"^\S+$")],
               Annotated[int, Field(strict=True, gt=0, le=MAX_WINDOW)]]


def configured_windows(provider):
    """Preserve valid settings even if an old or hand-edited entry is malformed."""
    windows = provider.get("context_windows")
    if not isinstance(windows, dict):
        return {}
    return {name: size for name, size in windows.items()
            if isinstance(name, str) and name and not any(c.isspace() for c in name)
            and type(size) is int and 0 < size <= MAX_WINDOW}
