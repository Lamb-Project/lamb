"""Owned upload references for AAC. Model-supplied paths never select arbitrary files."""
import os
from pathlib import Path
import tempfile
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2] / 'static' / 'public'
MAX_BYTES = 10 * 1024 * 1024

def attachment_name(suffix, transfer_id=None):
    """Use a fresh name, or a recoverable, owner-relative name for a reviewed Moodle transfer."""
    identity = UUID(str(transfer_id)) if transfer_id else uuid4()
    if identity.version != 4 or suffix not in {'.txt','.md','.json','.pdf'}:
        raise ValueError('Invalid attachment name')
    return 'aac_' + identity.hex + suffix


def stage_attachment(folder, suffix, content, transfer_id=None):
    from lamb.private_storage import sync_directory
    path = folder / attachment_name(suffix,transfer_id)
    fd, temporary = tempfile.mkstemp(dir=folder,prefix='.stage-')
    try:
        with os.fdopen(fd,'wb') as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        # Publish only a complete file. An existing reference is never overwritten.
        os.link(temporary,path)
        sync_directory(folder)
        return path
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def owned_file(reference: str, user_id: int) -> Path:
    if not isinstance(reference, str) or not reference or '\\' in reference:
        raise ValueError('Invalid uploaded-file reference')
    relative = Path(reference)
    if relative.is_absolute() or '..' in relative.parts or len(relative.parts) != 2 or relative.parts[0] != str(user_id):
        raise ValueError('File reference must belong to the authenticated user')
    path = ROOT / relative
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file() or path.resolve().parent != (ROOT / str(user_id)).resolve():
        raise ValueError('Uploaded file not found or not owned')
    if path.stat().st_size > MAX_BYTES:
        raise ValueError('File exceeds 10 MiB limit')
    return path
