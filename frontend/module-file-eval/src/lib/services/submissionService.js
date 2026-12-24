import { downloadName } from './downloadName.js';
import { apiDownload, apiFetch, apiUpload } from './api.js';

/** @type {WeakMap<File, {activity: string, previous: string, note: string, key: string}>} */
const pending = new WeakMap();

/**
 * @param {number|string} activityId
 * @param {File} file
 * @param {string} [studentNote]
 * @param {string} [previous]
 * @returns {Promise<{submission: import('./assessment').LearnerSubmission}>}
 */
export async function uploadFile(activityId, file, studentNote = '', previous = 'none') {
	const fd = new FormData();
	fd.append('file', file);
	if (studentNote) fd.append('student_note', studentNote);
	const activity = String(activityId);
	let attempt = pending.get(file);
	if (!attempt || attempt.activity !== activity || attempt.note !== studentNote || attempt.previous !== previous) {
		attempt = { activity, previous, note: studentNote, key: crypto.randomUUID() };
		pending.set(file, attempt);
	}
	const headers = { 'Idempotency-Key': attempt.key, 'X-Previous-Submission': previous };
	try {
		const result = await apiUpload(`/activities/${activityId}/submissions`, fd, headers);
		pending.delete(file);
		return result;
	} catch (error) {
		// Read back this exact upload, including when the deadline has just passed.
		try {
			const submission = await apiFetch(`/submissions/me?activity_id=${activityId}`, { headers });
			pending.delete(file);
			return { submission };
		} catch {
			throw error;
		}
	}
}

/** @param {number|string} activityId */
export async function getMySubmission(activityId) {
	return apiFetch(`/submissions/me?activity_id=${activityId}`);
}

/**
 * @param {string} groupCode
 * @param {number|string} activityId
 * @returns {Promise<{submission: import('./assessment').LearnerSubmission}>}
 */
export async function joinGroup(groupCode, activityId) {
	return apiFetch(`/submissions/join?activity_id=${activityId}`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ group_code: groupCode })
	});
}

/**
 * @param {string} fileSubmissionId
 * @returns {Promise<import('./assessment').Member[]>}
 */
export async function getGroupMembers(fileSubmissionId) {
	return apiFetch(`/submissions/${fileSubmissionId}/members`);
}

/** @param {number|string} activityId */
export async function downloadMyFile(activityId) {
	const res = await apiDownload(`/submissions/my-file/download?activity_id=${activityId}`);
	const blob = await res.blob();
	const a = document.createElement('a');
	a.href = URL.createObjectURL(blob);
	a.download = downloadName(res.headers.get('content-disposition'));
	a.click();
	URL.revokeObjectURL(a.href);
}
