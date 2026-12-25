"""Where the Library keeps its files, and its limits. Read once, on import."""
import os
import stat
from pathlib import Path

from lamb.data_path import configured_root, validate_private_path


def _data_dir() -> Path:
    """An installation upgraded from the separate Library Manager points this at its old volume."""
    value = os.getenv("LAMB_LIBRARY_PATH", "").strip()
    if not value:
        return configured_root() / "library"
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Set LAMB_LIBRARY_PATH to an absolute private persistent directory")
    return validate_private_path(path)


def _positive(name: str, default: int) -> int:
    value = int(os.getenv(name) or default)
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


ENABLED: bool = os.getenv("LAMB_LIBRARY_SERVER_ENABLE", "DISABLE").upper().strip() != "DISABLE"

DATA_DIR: Path = _data_dir()
CONTENT_DIR: Path = DATA_DIR / "content"
UPLOAD_DIR: Path = DATA_DIR / "tmp-uploads"
DB_PATH: Path = DATA_DIR / "library-manager.db"

MAX_CONCURRENT_IMPORTS: int = _positive("LAMB_LIBRARY_CONCURRENT_IMPORTS", 3)
IMPORT_TASK_TIMEOUT_SECONDS: int = _positive("LAMB_LIBRARY_IMPORT_TIMEOUT_SECONDS", 600)
MAX_JOB_ATTEMPTS: int = _positive("LAMB_LIBRARY_IMPORT_ATTEMPTS", 3)
MAX_UPLOAD_SIZE_BYTES: int = _positive("LAMB_LIBRARY_MAX_UPLOAD_BYTES", 500 * 1024 * 1024)
MAX_ZIP_IMPORT_SIZE_BYTES: int = _positive("LAMB_LIBRARY_MAX_ZIP_BYTES", 200 * 1024 * 1024)

# Converters run under this otherwise unused system ID when LAMB runs as root, as in its image.
CONVERTER_ID = 64001


def converter_id() -> int | None:
    return CONVERTER_ID if os.geteuid() == 0 else None


def _close_to_others(folder: Path) -> None:
    mode = stat.S_IMODE(folder.stat().st_mode)
    if mode & 0o007:
        folder.chmod(mode & ~0o007)


def ensure_directories() -> None:
    """Create the store. Keep LAMB's data and the Library out of reach of the converters."""
    CONTENT_DIR.mkdir(parents=True, exist_ok=True)
    if converter_id() is not None:
        _close_to_others(DATA_DIR)
        _close_to_others(configured_root())
