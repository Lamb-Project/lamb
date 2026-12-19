"""The SQLite files and the private services must agree on one storage location."""
import os
from pathlib import Path


def validate_private_path(path):
    path = Path(path)
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("Unsafe private storage path")
    public = (Path(__file__).resolve().parents[1] / "static").resolve()
    resolved = path.resolve()
    if any(str(p).casefold() == str(public).casefold() for p in (resolved, *resolved.parents)):
        raise ValueError("Private storage must be outside static")
    if resolved == resolved.parent or (path.exists() and not path.is_dir()):
        raise ValueError("Use a dedicated directory for private storage")
    return path


def configured_root():
    """Validate before opening SQLite, including on CLI and worker startup."""
    value = os.environ.get("LAMB_DB_PATH", "")
    path = Path(value)
    if not value or not path.is_absolute() or ".." in path.parts:
        raise ValueError("Set LAMB_DB_PATH to an absolute private persistent directory")
    try:
        return validate_private_path(path)
    except ValueError as exc:
        raise ValueError(f"Invalid LAMB_DB_PATH. {exc}") from exc
