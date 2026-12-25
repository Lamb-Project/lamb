"""Which new Knowledge Base replaces an old source, and what an assistant used before (#665).

An old source is a Knowledge Base on the old KB Server, or the single file of an
assistant. LAMB 1.2 removes this module with the old KB Server.
"""
from contextlib import closing
import json
import sqlite3
import time

from lamb.database_manager import LambDatabaseManager
from lamb.services.assistant_config_rules import parsed_metadata

SINGLE = "file"
KEYS = {"kb": "registry_id", "assistant": "assistant_id"}
# What a switch changes in an assistant, and what going back restores. Everything else is the teacher's.
SOURCE = ("rag_processor", "file_path")


def migrate(cursor, prefix):
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {prefix}legacy_moves (
        id INTEGER PRIMARY KEY,
        registry_id INTEGER UNIQUE REFERENCES {prefix}kb_registry(id) ON DELETE CASCADE,
        assistant_id INTEGER UNIQUE REFERENCES {prefix}assistants(id) ON DELETE CASCADE,
        kb_id TEXT,
        library_id TEXT,
        files TEXT NOT NULL DEFAULT '{{}}',
        previous TEXT,
        CHECK ((registry_id IS NULL) != (assistant_id IS NULL))
    )""")


def _open():
    db = LambDatabaseManager()
    connection = db.get_connection()
    if connection is None:
        raise sqlite3.OperationalError("Database unavailable")
    connection.row_factory = sqlite3.Row
    return closing(connection), connection, db.table_prefix


def _move(row):
    return row and {**dict(row), "files": json.loads(row["files"]),
                    "previous": json.loads(row["previous"]) if row["previous"] else None}


def find(kind: str, key: int) -> dict | None:
    closed, c, p = _open()
    with closed:
        return _move(c.execute(f"SELECT * FROM {p}legacy_moves WHERE {KEYS[kind]}=?", (key,)).fetchone())


def settle(kind: str, key: int, old: dict | None, kb_id: str, library_id: str) -> dict:
    """Record the new Knowledge Base. The first of two simultaneous requests wins: compare the answer."""
    closed, c, p = _open()
    with closed, c:
        c.execute(f"INSERT OR IGNORE INTO {p}legacy_moves ({KEYS[kind]}) VALUES (?)", (key,))
        c.execute(f"""UPDATE {p}legacy_moves SET kb_id=?, library_id=?, files='{{}}'
                      WHERE {KEYS[kind]}=? AND kb_id IS ?""",
                  (kb_id, library_id, key, old and old["kb_id"]))
        return _move(c.execute(f"SELECT * FROM {p}legacy_moves WHERE {KEYS[kind]}=?", (key,)).fetchone())


def record(move_id: int, file_id: str, result: dict) -> None:
    """The document that a file became, or the reason why it could not be copied."""
    closed, c, p = _open()
    with closed, c:
        c.execute(f"UPDATE {p}legacy_moves SET files=json_set(files, ?, json(?)) WHERE id=?",
                  (f'$."{file_id}"', json.dumps(result), move_id))


def _change(c, p, assistant_id, seen, collections, source):
    """Only if nobody has changed the assistant since it was read."""
    metadata = {**parsed_metadata(seen.api_callback), **source}
    return c.execute(f"""UPDATE {p}assistants SET RAG_collections=?, api_callback=?, updated_at=?
                         WHERE id=? AND COALESCE(RAG_collections, '')=? AND COALESCE(api_callback, '')=?""",
                     (collections, json.dumps(metadata), int(time.time()), assistant_id,
                      seen.RAG_collections or "", seen.api_callback or "")).rowcount == 1


def switch(assistant_id: int, seen, kb_ids: list[str]) -> bool:
    """The same assistant searches the new Knowledge Bases. Remembers what it used."""
    metadata = parsed_metadata(seen.api_callback)
    previous = {"RAG_collections": seen.RAG_collections or "", **{key: metadata.get(key, "") for key in SOURCE}}
    closed, c, p = _open()
    with closed, c:
        c.execute("BEGIN IMMEDIATE")
        if not _change(c, p, assistant_id, seen, ",".join(kb_ids), {"rag_processor": "context_aware_rag", "file_path": ""}):
            return False
        c.execute(f"INSERT OR IGNORE INTO {p}legacy_moves (assistant_id) VALUES (?)", (assistant_id,))
        c.execute(f"UPDATE {p}legacy_moves SET previous=? WHERE assistant_id=?", (json.dumps(previous), assistant_id))
        return True


def back(assistant_id: int, seen, previous: dict) -> bool:
    closed, c, p = _open()
    with closed, c:
        c.execute("BEGIN IMMEDIATE")
        if not _change(c, p, assistant_id, seen, previous["RAG_collections"], {key: previous[key] for key in SOURCE}):
            return False
        c.execute(f"UPDATE {p}legacy_moves SET previous=NULL WHERE assistant_id=?", (assistant_id,))
        return True
