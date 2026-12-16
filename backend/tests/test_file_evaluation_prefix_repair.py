"""Upgrade rehearsal for the assessment tables originally created with an empty prefix."""
from contextlib import closing
import sqlite3

import pytest

from lamb.modules.file_evaluation import migrations as schema

SUB = "mod_file_eval_submissions"
LINK = "mod_file_eval_student_submissions"
GRADE = "mod_file_eval_grades"
TABLES = (SUB, LINK, GRADE)


def populate(db, *, prefix="", old=False, quoted=False):
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute("CREATE TABLE T_lti_activities(id INTEGER PRIMARY KEY, activity_type TEXT, organization_id INTEGER)")
    db.executemany("INSERT INTO T_lti_activities VALUES (?, 'file_evaluation', ?)", [(7, 1), (12, 4)])
    for statement in schema.MIGRATION_SQL:
        sql = statement.format(table_prefix=prefix)
        if old:
            sql = sql.replace("student_name            TEXT,", "")
        if quoted:
            sql = sql.replace("REFERENCES lti_activities(", 'references "lti_activities" (')
        db.execute(sql)
    db.execute(f"ALTER TABLE {SUB} ADD COLUMN extension BLOB")
    db.execute(f"CREATE INDEX test_name ON {SUB}(file_name) WHERE uploaded_at > 0")
    db.execute(f"CREATE VIEW test_links AS SELECT s.file_name, l.student_id FROM {LINK} l JOIN {SUB} s "
               "ON s.id=l.file_submission_id")
    db.execute("CREATE TABLE edits(student TEXT)")
    db.execute(f"CREATE TRIGGER mark_link AFTER UPDATE OF student_id ON {LINK} "
               "BEGIN INSERT INTO edits VALUES(NEW.student_id); END")
    for n, activity in enumerate([7, 12]):
        db.execute(f"""INSERT INTO {SUB}
            (id,activity_id,file_name,file_path,uploaded_by,uploaded_at,student_note,evaluation_status,extension)
            VALUES(?,?,?,?,?,100,'Notes · ð','complete',?)""",
            (f"file-{n}", activity, f"fitxa-{n}.pdf", f"private/test/{n}", f"user-{n}", bytes([0, n, 255])))
        db.execute(f"""INSERT INTO {GRADE}
            (id,file_submission_id,ai_score,ai_comment,score,comment,created_at,updated_at)
            VALUES(?,?,8.25,'draft',9.5,'reviewed',150,175)""", (f"grade-{n}", f"file-{n}"))
        for k in range(3):
            db.execute(f"""INSERT INTO {LINK}
                (id,file_submission_id,student_id,activity_id,lis_result_sourcedid,joined_at,sent_to_moodle,sent_to_moodle_at)
                VALUES(?,?,?,?,?,110,?,?)""",
                (f"link-{n}-{k}", f"file-{n}", f"student-{k}", activity, f"receipt-{n}-{k}",
                 k % 2, 200 if k % 2 else None))
    db.commit()


def rows(db):
    return [db.execute(f"SELECT rowid, * FROM {table} ORDER BY rowid").fetchall() for table in TABLES]


def structure(db):
    return db.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name").fetchall()


def targets(db):
    return [fk[2] for table in TABLES for fk in db.execute(f"PRAGMA foreign_key_list({table})")
            if fk[3] == 'activity_id']


@pytest.mark.parametrize("old,quoted", [(True,False), (False,False), (False,True)])
@pytest.mark.parametrize("foreign_keys", [0,1])
def test_repair_keeps_original_records_constraints_and_custom_objects(tmp_path, old, quoted, foreign_keys):
    path = tmp_path / "school.db"
    with closing(sqlite3.connect(path)) as db:
        populate(db, old=old, quoted=quoted)
        before = rows(db)
        assert [len(table) for table in before] == [2,6,2]
        db.execute(f"PRAGMA foreign_keys={foreign_keys}")
        db.execute(f"PRAGMA legacy_alter_table={1-foreign_keys}")
        schema.repair_file_eval_schema_if_needed(db, "T_")
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == foreign_keys
        assert db.execute("PRAGMA legacy_alter_table").fetchone()[0] == 1-foreign_keys
        assert not db.in_transaction and rows(db) == before
        assert db.execute("SELECT count(*) FROM test_links").fetchone()[0] == 6
        assert any(row[1] == "test_name" for row in db.execute(f"PRAGMA index_list({SUB})"))
        assert targets(db) == ["T_lti_activities"] * 2
        assert list(db.execute("PRAGMA foreign_key_check")) == []
        if old:
            assert all(col[1] != "student_name" for col in db.execute(f"PRAGMA table_info({LINK})"))
        schema.ensure_mod_file_eval_student_name_column(db)
        for sql in schema.MIGRATION_SQL:
            db.execute(sql.format(table_prefix="T_"))
        db.commit()
        original = (structure(db), rows(db))
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        count = db.total_changes
        schema.repair_file_eval_schema_if_needed(db, "T_")
        schema.ensure_mod_file_eval_student_name_column(db)
        assert db.total_changes == count and (structure(db), rows(db)) == original
        db.execute(f"UPDATE {LINK} SET student_id='new' WHERE id='link-0-0'")
        assert db.execute("SELECT student FROM edits").fetchall() == [("new",)]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(f"UPDATE {LINK} SET student_id='student-1' WHERE id='link-0-0'")
        # A disposable delete proves the original cascade still reaches the right class only.
        db.execute("DELETE FROM T_lti_activities WHERE id=7")
        assert [len(group) for group in rows(db)] == [1,3,1]
        assert db.execute(f"SELECT id FROM {GRADE}").fetchall() == [("grade-1",)]


@pytest.mark.parametrize("problem", ["other_table", "wrong_kind", "orphan", "wrong_activity",
                                     "grade", "student", "other_prefix", "missing_parent"])
def test_unresolved_ownership_never_moves_or_discards_work(problem):
    with closing(sqlite3.connect(":memory:")) as db:
        populate(db, prefix="OTHER_" if problem == "other_prefix" else "")
        if problem == "other_table":
            db.execute("CREATE TABLE lti_activities AS SELECT * FROM T_lti_activities")
        if problem == "wrong_kind":
            db.execute("UPDATE T_lti_activities SET activity_type='chat' WHERE id=12")
        if problem == "orphan":
            db.execute("DELETE FROM T_lti_activities WHERE id=7")
        if problem == "wrong_activity":
            db.execute(f"UPDATE {LINK} SET student_id='different',activity_id=7 WHERE id='link-1-2'")
        if problem == "grade":
            db.execute(f"UPDATE {GRADE} SET file_submission_id='gone' WHERE id='grade-0'")
        if problem == "student":
            db.execute(f"UPDATE {LINK} SET file_submission_id='gone' WHERE id='link-0-1'")
        if problem == "missing_parent":
            db.execute("ALTER TABLE T_lti_activities RENAME TO missing")
        db.commit()
        before = structure(db), rows(db)
        db.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(schema.AssessmentSchemaError):
            schema.repair_file_eval_schema_if_needed(db, "T_")
        assert (structure(db), rows(db)) == before
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert not db.in_transaction


def test_failure_after_first_table_swap_rolls_back_both(tmp_path, monkeypatch):
    path = tmp_path / "school.db"
    with closing(sqlite3.connect(path)) as db:
        populate(db)
        db.execute("PRAGMA foreign_keys=ON")
        before = structure(db), rows(db)
        rebuild = schema._rebuild
        def fail_second(connection, table, expected):
            if table == LINK:
                assert targets(connection) == ["T_lti_activities","lti_activities"]
                raise sqlite3.OperationalError("simulated disk failure")
            rebuild(connection, table, expected)
        monkeypatch.setattr(schema, "_rebuild", fail_second)
        with pytest.raises(sqlite3.OperationalError, match="disk failure"):
            schema.repair_file_eval_schema_if_needed(db, "T_")
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert db.execute("PRAGMA legacy_alter_table").fetchone()[0] == 0
    with closing(sqlite3.connect(path)) as db:
        assert (structure(db), rows(db)) == before


def test_repair_does_not_commit_or_rollback_a_callers_transaction():
    with closing(sqlite3.connect(":memory:")) as db:
        populate(db)
        db.execute("INSERT INTO edits VALUES('unsaved')")
        with pytest.raises(schema.AssessmentSchemaError, match="idle"):
            schema.repair_file_eval_schema_if_needed(db,"T_")
        assert db.in_transaction and list(db.execute("SELECT * FROM edits")) == [("unsaved",)]
        db.rollback()
        assert list(db.execute("SELECT * FROM edits")) == []


def test_empty_fresh_and_correctly_prefixed_are_idempotent():
    with closing(sqlite3.connect(":memory:")) as db:
        schema.repair_file_eval_schema_if_needed(db,"T_")
        assert structure(db) == []
        populate(db, prefix="T_")
        before = structure(db), rows(db)
        schema.repair_file_eval_schema_if_needed(db,"T_")
        assert (structure(db), rows(db)) == before


def test_simultaneous_startups_agree_on_the_repaired_schema(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    path = tmp_path / "school.db"
    with closing(sqlite3.connect(path)) as db:
        populate(db, old=True)
        before = rows(db)
    gate = Barrier(4)
    def initialize(_):
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            gate.wait(timeout=10)
            schema.repair_file_eval_schema_if_needed(db, "T_")
            schema.ensure_mod_file_eval_student_name_column(db)
            db.commit()
            assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            return targets(db)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(initialize, range(4))) == [["T_lti_activities"] * 2] * 4
    with closing(sqlite3.connect(path)) as db:
        submissions, students, grades = rows(db)
        assert [submissions, [row[:-1] for row in students], grades] == before
        assert list(db.execute("PRAGMA foreign_key_check")) == []


@pytest.mark.parametrize("empty", [False, True])
def test_one_legacy_reference_in_a_mixed_schema(empty):
    with closing(sqlite3.connect(":memory:")) as db:
        populate(db)
        if empty:
            for table in (GRADE, LINK, SUB):
                db.execute(f"DELETE FROM {table}")
            db.execute("CREATE TABLE lti_activities(id INTEGER PRIMARY KEY)")
        db.execute("PRAGMA legacy_alter_table=ON")
        schema._rebuild(db, SUB, "T_lti_activities")
        db.commit()
        db.execute("PRAGMA legacy_alter_table=OFF")
        before = rows(db)
        assert targets(db) == ["T_lti_activities", "lti_activities"]
        schema.repair_file_eval_schema_if_needed(db, "T_")
        assert targets(db) == ["T_lti_activities"] * 2
        assert rows(db) == before
