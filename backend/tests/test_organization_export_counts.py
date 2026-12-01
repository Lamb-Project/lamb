"""The organization export reports its real numbers of users, assistants and knowledge bases (#596)."""
import sqlite3
from unittest.mock import MagicMock, patch

from lamb.database_manager import LambDatabaseManager


def test_counts_are_per_organization():
    conn = sqlite3.connect(":memory:")
    for table in ("T_Creator_users", "T_assistants", "T_kb_registry"):
        conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, organization_id INTEGER)")
    conn.executemany("INSERT INTO T_Creator_users (organization_id) VALUES (?)", [(7,), (7,), (7,), (8,)])
    conn.executemany("INSERT INTO T_assistants (organization_id) VALUES (?)", [(7,), (8,), (8,)])
    conn.executemany("INSERT INTO T_kb_registry (organization_id) VALUES (?)", [(7,), (7,)])
    db = LambDatabaseManager.__new__(LambDatabaseManager)
    db.table_prefix = "T_"
    keep = MagicMock(wraps=conn)
    keep.close = MagicMock()
    with patch.object(LambDatabaseManager, "get_connection", return_value=keep), \
         patch.object(LambDatabaseManager, "_get_table_name", side_effect=lambda name: "T_" + name):
        assert db.count_organization_resources(7) == {"users_count": 3, "assistants_count": 1, "collections_count": 2}
        assert db.count_organization_resources(9) == {"users_count": 0, "assistants_count": 0, "collections_count": 0}
