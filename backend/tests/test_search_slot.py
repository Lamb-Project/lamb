"""Exercise the same Unicode search under each read scope, including failure."""

import sqlite3

import pytest

from lamb import list_query
from lamb.evaluaitor.rubric_database import RubricDatabaseManager
from lamb.teams.directory import list_teams
from tests.test_admin_keys import place


def test_search_slot_is_shared_by_the_count_and_page(place, monkeypatch):
    # Check the real statements, not timing or the order in which threads run.
    db = place["db"]
    rubrics = RubricDatabaseManager()
    rubrics.db_manager = db
    connect = db.get_connection
    observed = []

    def traced():
        conn = connect()
        conn.set_trace_callback(lambda sql: observed.append((sql, list_query._search_lock.locked())))
        return conn

    monkeypatch.setattr(db, "get_connection", traced)
    email = place["people"]["member"][0]["email"]
    org = place["orgs"]["home"]
    for search in ("Gènere", None, "  "):
        options = dict(limit=10, offset=0, search=search)
        for query in (
            lambda: db.get_assistants_by_owner_paginated(email, **options),
            lambda: db.get_creator_users_filtered(**options),
            lambda: db.get_user_prompt_templates(email, org, **options),
            lambda: rubrics.picker_page(email, org, **options),
            lambda: rubrics.rubric_page(owner_email=email, filters={"search": search}),
            lambda: rubrics.rubric_page(owner_email=email, filters={"subject": search}),
            lambda: rubrics.rubric_page(owner_email=email, filters={"grade_level": search}),
            lambda: list_teams(db, org, **options),
        ):
            observed.clear()
            query()
            statements = [(sql, locked) for sql, locked in observed if sql.strip().startswith(("SELECT", "CREATE TEMP TABLE"))]
            assert len(statements) >= 2
            assert all(locked == bool(search and search.strip()) for _, locked in statements)
            if search and search.strip():
                assert sum("lamb_match_" in sql for sql, _ in statements) == 1
                assert sum("FROM temp.list_hit" in sql for sql, _ in statements) == 2
            else:
                assert all("list_hit" not in sql for sql, _ in statements)
            assert not list_query._search_lock.locked()


def test_a_failed_search_releases_the_next_reader(place, monkeypatch):
    db = place["db"]
    monkeypatch.setattr(db, "get_connection", lambda: sqlite3.connect(":memory:"))
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        db.get_creator_users_filtered(search="Biologia")
    assert not list_query._search_lock.locked()
