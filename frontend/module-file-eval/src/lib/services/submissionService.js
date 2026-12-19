import { apiDownload, apiFetch, apiUpload } from './api.js';

/**
 * @param {number|string} activityId
 * @param {File} file
 * @param {string} [studentNote]
 * @returns {Promise<{submission: import('./assessment').LearnerSubmission}>}
 */
export async function uploadFile(activityId, file, studentNote = '') {
	const fd = new FormData();
	fd.append('file', file);
	if (studentNote) fd.append('student_note', studentNote);
	return apiUpload(`/activities/${activityId}/submissions`, fd);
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
	const cd = res.headers.get('content-disposition') || '';
	const match = cd.match(/filename="?([^"]+)"?/);
	a.download = match ? match[1] : 'download';
	a.click();
	URL.revokeObjectURL(a.href);
}
