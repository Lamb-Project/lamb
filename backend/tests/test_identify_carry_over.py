"""Existing activities keep what they showed their teachers (Marc, 14 December 2026: "carry it over").

Before 0.9 an activity whose teachers could read its transcripts showed each student's name as the
LMS sent it. The upgrade adds the setting that says whether names are shown; such an activity keeps
showing them, every other existing activity becomes readable by its teachers without names
(migration 45), and a new activity is confidential unless its teacher chooses otherwise (decision 35).
"""
import sqlite3
from types import SimpleNamespace

from lamb.migrations import MigrationRunner


def _old_store():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE T_lti_activities (id INTEGER PRIMARY KEY, activity_type TEXT, "
               "chat_visibility_enabled INTEGER NOT NULL DEFAULT 0)")
    db.executemany("INSERT INTO T_lti_activities VALUES (?,?,?)",
                   [(1, "chat", 1), (2, "chat", 0), (3, None, 1), (4, "file_eval", 1)])
    return db, MigrationRunner(SimpleNamespace(table_prefix="T_"))


def names_shown(db):
    return dict(db.execute("SELECT id, identify_chat_originator FROM T_lti_activities"))


def test_an_old_activity_that_showed_names_keeps_them_and_the_others_become_confidential():
    db, runner = _old_store()
    runner._add_identify_chat_originator(db.cursor())
    assert names_shown(db) == {1: 1, 2: 0, 3: 1, 4: 0}


def test_the_carry_over_runs_once_so_a_teachers_later_choice_stands():
    db, runner = _old_store()
    runner._add_identify_chat_originator(db.cursor())
    db.execute("UPDATE T_lti_activities SET identify_chat_originator=0 WHERE id=1")
    runner._add_identify_chat_originator(db.cursor())
    assert names_shown(db)[1] == 0


def test_a_new_activity_is_confidential_unless_its_teacher_chooses():
    db, runner = _old_store()
    runner._add_identify_chat_originator(db.cursor())
    db.execute("INSERT INTO T_lti_activities (id, activity_type, chat_visibility_enabled) VALUES (5, 'chat', 1)")
    assert names_shown(db)[5] == 0


def test_an_installation_without_activity_kinds_carries_every_activity_over():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE T_lti_activities (id INTEGER PRIMARY KEY, chat_visibility_enabled INTEGER NOT NULL DEFAULT 0)")
    db.executemany("INSERT INTO T_lti_activities VALUES (?,?)", [(1, 1), (2, 0)])
    MigrationRunner(SimpleNamespace(table_prefix="T_"))._add_identify_chat_originator(db.cursor())
    assert names_shown(db) == {1: 1, 2: 0}


def test_a_store_whose_activities_never_had_the_transcript_switch_gets_the_setting_and_no_error():
    # The migration runner's old-database tests build lti_activities without chat_visibility_enabled;
    # the carry-over of 939793cc failed there with "no such column" (backend suite, 14 December 2026).
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE T_lti_activities (id INTEGER PRIMARY KEY, activity_type TEXT)")
    db.executemany("INSERT INTO T_lti_activities VALUES (?,?)", [(1, "chat"), (2, None)])
    MigrationRunner(SimpleNamespace(table_prefix="T_"))._add_identify_chat_originator(db.cursor())
    assert names_shown(db) == {1: 0, 2: 0}
