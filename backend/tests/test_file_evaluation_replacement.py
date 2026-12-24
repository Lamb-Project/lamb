"""A new PDF needs a new review, even if an old write is in flight."""
import asyncio
from contextlib import closing
from pathlib import Path
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import config
from lamb import access_keys, database_manager, lti_activity_manager
from lamb.lti13.store import migrate
from lamb.modules.file_evaluation.schemas import GradeProposal
from lamb.modules.file_evaluation import evaluation_service, grade_service, migrations, service
from lamb.modules.file_evaluation.document_extractor import DocumentExtractor
from lamb.modules.file_evaluation.evaluator_client import EvaluatorClient
from lamb.modules.file_evaluation.lti_passback import LTIGradePassback as Passback
from lamb.modules.file_evaluation.replacement import SubmissionReplaced
from lamb.modules.file_evaluation.storage_service import FileStorageService as Store


@pytest.fixture(params=[True, False], ids=['foreign_keys', 'legacy_connection'])
def activity(request, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'LAMB_DB_PATH', str(tmp_path))

    def connect():
        conn = sqlite3.connect(tmp_path / 'fixture.db', timeout=0.25)
        if request.param:
            conn.execute('PRAGMA foreign_keys=ON')
        return conn

    with closing(connect()) as conn, conn:
        conn.execute("""CREATE TABLE T_lti_activities(id INTEGER PRIMARY KEY, setup_config TEXT,
                     resource_link_id TEXT, lis_outcome_service_url TEXT)""")
        conn.execute("INSERT INTO T_lti_activities VALUES (1,?,'one','https://fixture.invalid')",
                     (json.dumps({'submission_type': 'individual'}),))
        conn.execute("INSERT INTO T_lti_activities VALUES (2,?,'two','https://fixture.invalid')",
                     (json.dumps({'submission_type': 'group', 'max_group_size': 3}),))
        conn.execute("ALTER TABLE T_lti_activities ADD COLUMN organization_id INTEGER DEFAULT 1")
        conn.execute("ALTER TABLE T_lti_activities ADD COLUMN status TEXT DEFAULT 'active'")
        conn.execute("CREATE TABLE T_organizations(id INTEGER PRIMARY KEY, slug TEXT, config TEXT)")
        conn.execute("INSERT INTO T_organizations VALUES(1, 'lamb', '{}')")
        for sql in migrations.MIGRATION_SQL:
            conn.execute(sql.format(table_prefix='T_'))
        migrate(conn.cursor(), 'T_')
    db = SimpleNamespace(table_prefix='T_', get_connection=connect, get_organization_by_slug=lambda slug: {})
    for module in (service, grade_service, evaluation_service, database_manager):
        monkeypatch.setattr(module, 'LambDatabaseManager', lambda: db)
    monkeypatch.setattr(lti_activity_manager, 'LtiActivityManager',
                        lambda: SimpleNamespace(get_lti_credentials=lambda: ('test', 'local')))
    monkeypatch.setattr(Passback, 'send_grade_to_moodle', lambda **kw: {'success': True})
    fixture = service.FileEvalService()

    def submit(name='same.pdf', who='owner', course=1, data=b'first', target='owner-target'):
        with closing(connect()) as conn, conn:
            conn.execute("""INSERT INTO mod_file_eval_learners
                (activity_id, installation, lms_user_id, student_id, protocol, sourcedid)
                VALUES (?, '', ?, ?, '1.1', ?) ON CONFLICT(student_id) DO UPDATE SET sourcedid=excluded.sourcedid""",
                         (course, who, who, target))
        return fixture.create_submission(course, who, name, b'%PDF-1.6 ' + data,
                                         'application/pdf', target, student_name=who)

    yield SimpleNamespace(svc=fixture, grade=fixture.grade_svc, connect=connect, submit=submit, root=tmp_path)
    with closing(connect()) as conn:
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []


def path(view):
    return Path(Store.resolve_path(view['file_submission']['file_path']))


def test_replacing_reviewed_pdf_starts_ungraded_and_keeps_prior_review_only_for_teacher(activity):
    old = activity.submit()
    file_id = old['file_submission']['id']
    activity.grade.upsert_ai_grade(file_id, 6, 'Proposed text')
    activity.grade.create_or_update_grade(file_id, 7, 'Old review')
    assert Passback.send_activity_grades(1)['sent'] == 1
    assert activity.svc.get_student_submission(1, 'owner')['grade']['score'] == 7
    fresh = activity.submit(data=b'new')
    assert path(old) != path(fresh) and not path(old).exists()
    assert path(fresh).read_bytes() == b'%PDF-1.6 new'
    assert fresh['file_submission']['id'] != file_id
    assert fresh['student_submission']['id'] == old['student_submission']['id']
    assert fresh['grade'] is None and not fresh['student_submission']['sent_to_moodle']
    assert 'Old review' not in json.dumps(fresh) and 'Proposed text' not in json.dumps(fresh)
    assert Passback.send_activity_grades(1)['sent'] == 0
    stale = GradeProposal(file_submission_id=file_id, ai_score=6, ai_comment='Proposed text')
    assert activity.grade.accept_ai_grades_for_activity(1, [stale]) == 0
    assert activity.svc.get_dashboard_stats(1) == {'total_submissions': 1, 'evaluated': 0, 'graded': 0, 'sent_to_moodle': 0}
    assert activity.submit('third.pdf')['grade'] is None
    reviewed, = activity.svc.get_submissions_by_activity(1)
    assert reviewed['grade'] is None and reviewed['previous_review']['grade']['score'] == 7
    assert reviewed['previous_review']['file_name'] == 'same.pdf'
    with pytest.raises(SubmissionReplaced):
        activity.grade.create_or_update_grade(file_id, 9, 'Saved from an old tab')
    with pytest.raises(SubmissionReplaced):
        activity.grade.upsert_ai_grade(file_id, 9, 'Late AI result')
    activity.grade.create_or_update_grade(reviewed['file_submission']['id'], 0, 'For the third PDF')
    assert Passback.send_activity_grades(1)['sent'] == 1
    assert activity.svc.get_student_submission(1, 'owner')['grade']['comment'] == 'For the third PDF'


def test_group_identity_and_each_grade_destination_survive_replacement(activity):
    first = activity.submit(course=2)
    old = first['file_submission']
    with closing(activity.connect()) as conn, conn:
        conn.execute("""INSERT INTO mod_file_eval_learners
            (activity_id, installation, lms_user_id, student_id, protocol, sourcedid)
            VALUES (2, '', 'second', 'second', '1.1', 'member-target')""")
    activity.svc.join_group(2, old['group_code'], 'second', 'member-target')
    activity.grade.create_or_update_grade(old['id'], 8)
    assert Passback.send_activity_grades(2)['sent'] == 2
    with pytest.raises(ValueError, match='original uploader'):
        activity.submit(who='second', course=2)
    assert path(first).exists()
    new = activity.submit('new.pdf', course=2, target='latest-owner')
    file = new['file_submission']
    for field in ('group_code', 'group_display_name', 'max_group_members'):
        assert file[field] == old[field]
    assert new['member_count'] == 2
    for who, dest in [('owner', 'latest-owner'), ('second', 'member-target')]:
        view = activity.svc.get_student_submission(2, who)
        assert "lis_result_sourcedid" not in view["student_submission"]
        with closing(activity.connect()) as conn:
            assert conn.execute("SELECT lis_result_sourcedid FROM mod_file_eval_student_submissions WHERE student_id=?",
                                (who,)).fetchone()[0] == dest
        assert view['file_submission']['id'] == file['id'] and view['grade'] is None
    activity.svc.join_group(2, old['group_code'], 'third', 'third-target')
    assert len(activity.svc.get_group_members(file['id'])) == 3
    assert len(list(activity.root.rglob('*.pdf'))) == 1


@pytest.mark.parametrize('fault', ['storage', 'database'])
def test_failed_replacement_preserves_old_grade_and_bytes(activity, fault):
    original = activity.submit()
    old = original['file_submission']['id']
    activity.grade.create_or_update_grade(old, 7, 'Approved')
    assert Passback.send_activity_grades(1)['sent'] == 1
    if fault == 'storage':
        with patch('os.fsync', side_effect=OSError('full')), pytest.raises(OSError, match='full'):
            activity.submit(data=b'replacement')
    else:
        with closing(activity.connect()) as conn:
            conn.execute("""CREATE TRIGGER reject_move BEFORE DELETE ON mod_file_eval_submissions
                          BEGIN SELECT RAISE(ABORT,'rollback'); END""")
        with pytest.raises(sqlite3.IntegrityError, match='rollback'):
            activity.submit(data=b'replacement')
    assert list(activity.root.rglob('*.pdf')) == [path(original)]
    assert path(original).read_bytes() == b'%PDF-1.6 first'
    assert activity.svc.get_student_submission(1, 'owner')['grade']['comment'] == 'Approved'


def test_replacement_during_return_cannot_publish_new_file(activity, monkeypatch):
    old = activity.submit()['file_submission']['id']
    activity.grade.create_or_update_grade(old, 4)

    def send(**kwargs):
        activity.submit('different.pdf')
        return {'success': True, 'status_code': 200}

    monkeypatch.setattr(Passback, 'send_grade_to_moodle', send)
    result = Passback.send_activity_grades(1)
    assert result['error_code'] == 'stale_grade' and result['failed'] == 1 and not result['success']
    assert activity.svc.get_student_submission(1, 'owner')['grade'] is None


def test_replacement_during_model_wait_does_not_grade_new_file_or_abort_batch(activity, monkeypatch):
    old = activity.submit()['file_submission']['id']
    other = activity.submit(who='another')['file_submission']['id']
    monkeypatch.setattr(access_keys, 'for_activity', lambda db, aid: object())
    monkeypatch.setattr(DocumentExtractor, 'extract_text_from_file', lambda file: Path(file).stem)

    async def evaluate(text, *args, **kwargs):
        if old in text:
            activity.submit('new.pdf')
        return {'success': True, 'score': 7, 'comment': 'First file'}

    monkeypatch.setattr(EvaluatorClient, 'evaluate_text', evaluate)
    monkeypatch.setattr(EvaluatorClient, 'parse_evaluation_response', lambda x: x)
    batch = evaluation_service.EvaluationService()
    request = batch.start_evaluation(1, [old, other])
    result = asyncio.run(batch.process_evaluation_batch(1, request["queued_ids"], '5', request["batch_id"]))
    assert [error['id'] for error in result['errors']] == [old]
    assert result['created'] == 1
    assert activity.grade.get_grade_by_submission(other)['ai_score'] == 7
    assert activity.grade.get_grade_by_submission(old) is None
    assert activity.svc.get_student_submission(1, 'owner')['grade'] is None


def test_write_returns_exact_review_without_opening_a_second_connection(activity, monkeypatch):
    file_id = activity.submit()['file_submission']['id']
    monkeypatch.setattr(activity.grade, 'get_grade_by_submission',
                        lambda *_: pytest.fail('A post-commit read can see another review or no row'))
    assert activity.grade.upsert_ai_grade(file_id, 5, 'proposal')['ai_score'] == 5
    assert activity.grade.create_or_update_grade(file_id, 8, 'review')['comment'] == 'review'
    second = activity.submit(who='another')['file_submission']['id']
    assert activity.grade.create_or_update_grade(second, 9)['score'] == 9
