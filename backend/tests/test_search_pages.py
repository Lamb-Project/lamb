"""Result ordering, scopes and read snapshots under one-pass Unicode filtering."""
from contextlib import closing
import sqlite3

import pytest

from lamb import list_query


def find(conn, term, size=5, offset=0, sort="ASC"):
    conditions = ["s.school=?"]
    active = list_query.search_terms(conn, ("s.title", "s.description"), term, conditions)
    scope = "FROM item s"
    total, page, values = list_query.page_filter(
        conn, scope, "WHERE " + " AND ".join(conditions), (1,), "s.id",
        f"s.title COLLATE NOCASE {sort}, s.id {sort}", size, offset, active)
    return total, lambda: conn.execute(f"SELECT s.id, s.title {scope} {page}", values).fetchall()


def catalog(conn):
    conn.execute("CREATE TABLE item(id INTEGER PRIMARY KEY, school INTEGER, title TEXT, description TEXT)")
    conn.executemany("INSERT INTO item VALUES (?, ?, ?, ?)", [
        (2, 1, "b", "FÍSICA"), (4, 1, "a", "Fi\u0301sica"), (3, 1, "A", "fi\u0301sica"),
        (1, 2, "A", "física"), (6, 1, "Física", None), (7, 1, "ab", "cd"), (8, 1, "ab", "%_cd")])
    conn.commit()


@pytest.mark.parametrize("direction", ["ASC", "DESC"])
@pytest.mark.parametrize("offset", [0, 2, 3, 4, 2**63 - 1])
def test_one_materialization_keeps_order_ties_and_total_at_any_offset(offset, direction):
    with closing(sqlite3.connect(":memory:")) as db:
        catalog(db)
        db.execute("PRAGMA reverse_unordered_selects=ON")
        db.execute("BEGIN")
        before = db.total_changes
        total, fetch = find(db, " FÍSICA  ", 2, offset, direction)
        ordered = [3, 4, 2, 6]
        if direction == "DESC":
            ordered.reverse()
        assert total == 4
        assert [row[0] for row in fetch()] == ordered[offset:offset+2]
        assert db.total_changes == before
        assert db.execute("SELECT COUNT(*) FROM main.sqlite_master WHERE name='list_hit'").fetchone()[0] == 0
        assert [c[1] for c in db.execute("PRAGMA temp.table_info(list_hit)")] == ["item"]


@pytest.mark.parametrize("term,ids", [("bc", []), ("%_", [8]), ("ab", [7, 8]), ("sic", [3, 4, 2, 6])])
def test_literal_fields_never_match_across_a_column_boundary(term, ids):
    with closing(sqlite3.connect(":memory:")) as db:
        catalog(db)
        total, fetch = find(db, term)
        assert total == len(ids)
        assert [row[0] for row in fetch()] == ids


def test_move_between_the_count_and_page_does_not_change_the_view(tmp_path):
    path = tmp_path / "catalog.db"
    with closing(sqlite3.connect(path)) as read, closing(sqlite3.connect(path)) as write:
        read.execute("PRAGMA journal_mode=WAL")
        catalog(read)
        read.execute("BEGIN")
        total, fetch = find(read, "Física")
        with write:
            write.execute("UPDATE item SET school=2, title='New school' WHERE id=2")
        assert total == 4
        assert fetch() == [(3, "A"), (4, "a"), (2, "b"), (6, "Física")]
        assert not write.execute("SELECT name FROM sqlite_temp_master").fetchall()
        with closing(sqlite3.connect(path)) as fresh:
            total, fetch = find(fresh, "Física")
            assert total == 3 and 2 not in [row[0] for row in fetch()]


def test_fields_are_folded_only_once_when_the_page_is_loaded(monkeypatch):
    folded = list_query.folded
    seen = []

    def watch(value):
        seen.append(value)
        return folded(value)

    with closing(sqlite3.connect(":memory:")) as db:
        catalog(db)
        db.execute("BEGIN")
        monkeypatch.setattr(list_query, "folded", watch)
        total, fetch = find(db, "física", 1, 3)
        assert total == 4 and seen.count("b") == 1
        after_count = seen.copy()
        assert fetch() == [(6, "Física")]
        assert seen == after_count
