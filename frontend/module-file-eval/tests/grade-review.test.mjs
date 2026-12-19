import test from 'node:test';
import assert from 'node:assert/strict';
import { proposalsOnPage, validGrade } from '../src/lib/services/gradeReview.js';

function row(id, changes = {}, state = 'completed') {
	return {
		file_submission: { id, file_name: id + '.pdf', evaluation_status: state },
		members: [{ student_name: 'Student ' + id }],
		grade: { ai_score: 9, ai_comment: 'Proposed', score: null, comment: null, ...changes }
	};
}

test('include both grade limits and require a finite number', () => {
	for (const n of [0, 3.25, 10]) assert.equal(validGrade(n), true);
	for (const n of [-1, 11, NaN, Infinity, undefined, null, '', true]) assert.equal(validGrade(n), false);
});

test('only selected proposals on the displayed page survive, without a teacher grade', () => {
	const rows = [row('a'), row('b'), row('c', { score: 0 }), row('d', { comment: 'Teacher' }),
		row('e', {}, 'processing'), row('f', { ai_score: 11 }), row('g', { ai_score: null })];
	const proposal = proposalsOnPage(rows, new Set(['a', 'c', 'd', 'e', 'f', 'g', 'next-page']));
	rows[0].grade.ai_comment = 'Changed meanwhile';
	assert.deepEqual(proposal, [{ label: 'Student a', filename: 'a.pdf',
		proposal: { file_submission_id: 'a', ai_score: 9, ai_comment: 'Proposed' } }]);
});
