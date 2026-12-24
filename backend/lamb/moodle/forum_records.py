"""Private record format shared by forum delivery and storage inspection."""
from pathlib import Path
import re

from lamb.private_storage import file_lock, read_json


DIRECTORY = "forum-outcomes"
MAX_OUTCOMES = 10_000
MAX_BYTES = 1024 * 1024


def folder(root, organization_id, owner_id):
    return Path(root) / DIRECTORY / str(int(organization_id)) / str(int(owner_id))


def pending(path):
    """Call only under the owner's lock. Do not silently drop malformed records."""
    try:
        records = read_json(path, MAX_BYTES)
    except FileNotFoundError:
        return {}
    if not all(re.fullmatch(r"[a-f0-9]{64}", name) and type(value) is int
               for name, value in records.items()):
        raise ValueError("Check the private Moodle forum delivery records")
    return records


def inventory(directory):
    count = size = 0
    if directory.exists():
        with file_lock(directory, blocking=False):
            path = directory / "pending.json"
            count = len(pending(path))
            size = path.stat().st_size if path.exists() else 0
    return {"records": count, "bytes": size, "quota_bytes": MAX_BYTES, "record_limit": MAX_OUTCOMES,
            "policy": "durable pending outcomes, verify twice before any resend"}
