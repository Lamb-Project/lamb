"""A Knowledge Base answers only from Libraries that its owner can open now."""
from lamb.database_manager import LambDatabaseManager


def readable(kb_id: str, library_ids) -> set[str]:
    """Unsharing or losing a Library withdraws its passages, without touching the Knowledge Base."""
    db = LambDatabaseManager()
    entry = db.get_kb_registry_entry(kb_id)
    if entry is None:
        return set()
    return {library for library in set(library_ids) if db.user_can_access_library(library, entry["owner_user_id"])[0]}
