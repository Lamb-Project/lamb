import { learnerLabel } from './learnerLabel.js';

/** @param {unknown} score */
export function validGrade(score) {
	return typeof score === 'number' && Number.isFinite(score) && score >= 0 && score <= 10;
}

/**
 * Snapshot exactly what the teacher can review on this page.
 * @param {import('./assessment').Review[]} rows
 * @param {Set<string>} selected
 */
export function proposalsOnPage(rows, selected) {
	return rows.flatMap(({ file_submission: file, members, grade }) => {
		if (!selected.has(file.id) || file.evaluation_status !== 'completed' ||
			!grade || grade.score != null || grade.comment || grade.ai_score == null ||
			!validGrade(grade.ai_score)) return [];
		return [{
			label: file.group_display_name || learnerLabel(members[0]),
			filename: file.file_name,
			proposal: {
				file_submission_id: file.id,
				ai_score: grade.ai_score,
				ai_comment: grade.ai_comment ?? null,
				...(grade.ai_score < 5 ? { acknowledged_failure: false } : {})
			}
		}];
	});
}
