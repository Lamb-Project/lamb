"""Private persistent Moodle data. Never put derived course data under /static."""
import shutil
from pathlib import Path


def private_root():
    from lamb.private_storage import data_root
    root = data_root() / 'moodle'
    public = (Path(__file__).resolve().parents[2] / 'static').resolve()
    if root == public or public in root.parents:
        from .policy import MoodleConfigurationError
        raise MoodleConfigurationError('LAMB_DB_PATH must be outside the static file directory')
    return root


def ensure_private(root):
    from lamb.private_storage import private_directory
    return private_directory(root)


def remove_retired_course_copies(legacy=None, target=None):
    """Upgrade only the three known organization/owner/course-cache layouts."""
    root = Path(target) if target is not None else private_root()
    old = Path(legacy) if legacy is not None else Path(__file__).resolve().parents[2] / 'static/public/.moodle'
    for base in (root, root / 'legacy-cache-archive', old):
        if not base.exists():
            continue
        if any(part.is_symlink() for part in (base, *base.absolute().parents)):
            raise ValueError('Unsafe Moodle storage directory')
        for org in _numeric_folders(base):
            for owner in _numeric_folders(org):
                folder = owner / 'course-cache'
                if folder.is_symlink():
                    raise ValueError('Unsafe Moodle course directory')
                if folder.is_dir():
                    try:
                        shutil.rmtree(folder)
                    except FileNotFoundError:
                        # Concurrent startup on another worker.
                        if folder.exists():
                            raise


def _numeric_folders(parent):
    for entry in parent.iterdir():
        if entry.name.isascii() and entry.name.isdecimal() and entry.name[0] != '0':
            if entry.is_symlink():
                raise ValueError('Unsafe Moodle owner directory')
            if entry.is_dir():
                yield entry
