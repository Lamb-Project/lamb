import { downloadName } from './downloadName.js';
import { apiDownload, apiFetch } from './api.js';

/**
 * @param {number|string} activityId
 * @returns {Promise<import('./assessment').InstructorView>}
 */
export async function getInstructorView(activityId) {
	const view = await apiFetch(`/activities/${activityId}/view`);
	if (!view?.activity_info || !view.setup_config || !Array.isArray(view.submissions)) {
		throw new Error('Invalid grading view');
	}
	return view;
}

/**
 * @param {number|string} activityId
 * @returns {Promise<import('./assessment').LearnerView>}
 */
export async function getLearnerView(activityId) {
	const view = await apiFetch(`/activities/${activityId}/view`);
	if (!view?.activity_info || !view.setup_config || !('submission' in view)) {
		throw new Error('Invalid submission view');
	}
	return view;
}

/** @param {number|string} activityId */
export async function getSubmissions(activityId) {
	return apiFetch(`/activities/${activityId}/submissions`);
}

/**
 * @param {number|string} activityId
 * @param {string[]} fileSubmissionIds
 * @param {boolean} resumeOnly
 */
export async function startEvaluation(activityId, fileSubmissionIds, resumeOnly = false) {
	return apiFetch(`/activities/${activityId}/evaluate`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ file_submission_ids: fileSubmissionIds, resume_only: resumeOnly })
	});
}

/**
 * @param {number|string} activityId
 * @returns {Promise<import('./assessment').Status>}
 */
export async function getEvaluationStatus(activityId) {
	return apiFetch(`/activities/${activityId}/evaluation-status`);
}

/**
 * @param {string} fileSubmissionId
 * @param {{score: number, comment: string, seen: {score: number|null, comment: string|null},
 *   acknowledged_failure: boolean}} grade `seen` is the final grade that the teacher had on screen.
 */
export async function updateGrade(fileSubmissionId, grade) {
	return apiFetch(`/grades/${fileSubmissionId}`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify(grade)
	});
}

/**
 * @param {number|string} activityId
 * @param {Array<{file_submission_id:string, ai_score:number, ai_comment:string|null}>} proposals
 */
export async function acceptAiGrades(activityId, proposals) {
	return apiFetch('/grades/activity/' + activityId + '/accept-ai-grades', {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ proposals })
	});
}

/**
 * @param {number|string} activityId
 * @returns {Promise<import('./assessment').GradeSync>}
 */
export async function syncGradesToMoodle(activityId) {
	return apiFetch(`/activities/${activityId}/grades/sync`, { method: 'POST' });
}

/**
 * Download a submission file by file_submission_id
 * @param {string} fileSubmissionId
 * @param {string} fileName
 */
export async function downloadSubmission(fileSubmissionId, fileName) {
	const res = await apiDownload(`/submissions/${fileSubmissionId}/download`);
	const blob = await res.blob();
	const a = document.createElement('a');
	a.href = URL.createObjectURL(blob);
	a.download = downloadName(res.headers.get('content-disposition'), fileName);
	a.click();
	URL.revokeObjectURL(a.href);
}

/**
 * Update activity configuration (description, deadline)
 * @param {number|string} activityId
 * @param {Object} config
 * @param {string} [config.description]
 * @param {import('./assessment').AssignmentPlacement} [config.assignment_to_evaluator]
 * @param {number|string|null} [config.deadline] Unix seconds or system wall time, null clears it
 */
export async function updateActivityConfig(activityId, config) {
	return apiFetch(`/activities/${activityId}/setup-config`, {
		method: 'PUT',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify(config)
	});
}
