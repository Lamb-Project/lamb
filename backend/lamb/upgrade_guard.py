"""Keep a verified pre-migration SQLite image. Full-volume backups are separate."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import logging
import os
from pathlib import Path
import sqlite3
import tempfile

from lamb.private_storage import atomic_json, private_directory

logger = logging.getLogger(__name__)


def _copy_database(source, destination):
    """Use a second reader while the runner holds BEGIN IMMEDIATE on the original."""
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader, \
            closing(sqlite3.connect(destination)) as copy:
        def progress(status, remaining, total):
            if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise RuntimeError("The pre-upgrade database could not be read consistently. Stop other writers.")

        reader.backup(copy, pages=512, progress=progress)
        if copy.execute("PRAGMA journal_mode=delete").fetchone()[0] != "delete":
            raise RuntimeError("Could not make a self-contained pre-upgrade database")
        if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("The pre-upgrade SQLite integrity check failed")
    destination.chmod(0o600)
    digest = hashlib.sha256()
    with destination.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        os.fsync(stream.fileno())
    return digest.hexdigest()


def before_upgrade(cursor, prefix, pending, applied, repairs):
    """Nothing to protect on a fresh install or an in-memory database."""
    if not pending and not repairs:
        return None
    if not applied:
        # Some older installations predate the version table. A new one has no school data.
        names = {row[0].lower() for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not any((prefix + table).lower() in names and
                   cursor.execute(f"SELECT 1 FROM {prefix}{table} LIMIT 1").fetchone()
                   for table in ("Creator_users", "assistants", "lti_activities", "student_chats",
                                 "lamb_chats", "conversations", "audit_log")):
            return None
    filename = next(path for _, name, path in cursor.execute("PRAGMA database_list") if name == "main")
    if not filename:
        return None
    source = Path(filename)
    try:
        root = private_directory(source.parent / "pre-migration")
        label = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-")
        folder = Path(tempfile.mkdtemp(dir=root, prefix=label))
        checksum = _copy_database(source, folder / "lamb_v4.db")
        info = {"format": 1, "scope": "sqlite-only", "applied_before": sorted(applied),
                "pending": pending, "identity_repairs": repairs, "prefix": prefix,
                "sha256": checksum, "state": "prepared"}
        atomic_json(folder / "manifest.json", info)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        raise RuntimeError("Cannot verify a private pre-migration copy. Check storage and stop other writers. "
                           "No migration was applied.") from error
    logger.warning("Verified SQLite recovery copy pre-migration/%s for migrations %s and identity repairs %s. "
                   "Keep the separate backup of all school files.", folder.name, pending, repairs)
    return folder, info


def record_changes(copy, results):
    """A prepared receipt is a plan. Only a committed receipt confirms that it ran."""
    if copy and results:
        folder, info = copy
        info["conversation_adjustments"] = results
        atomic_json(folder / "manifest.json", info)


def committed(copy):
    if copy:
        folder, info = copy
        try:
            atomic_json(folder / "manifest.json", {**info, "state": "committed"})
        except (OSError, ValueError):
            logger.warning("Migrations committed. Could not mark pre-migration/%s committed. "
                           "Check schema_version before recovery.", folder.name)
