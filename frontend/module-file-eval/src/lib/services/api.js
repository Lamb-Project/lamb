import { assessmentToken } from './assessmentSession.js';
export { getToken, getActivityId } from './assessmentSession.js';

function baseUrl() {
	const cfg = /** @type {any} */ (window).LAMB_CONFIG || {};
	return cfg.API_BASE_URL || '';
}

const MODULE_PREFIX = '/lamb/v1/modules/file_evaluation';

/**
 * Build an Error from a non-ok Response, parsing FastAPI's JSON `detail` when available.
 * The thrown error exposes `.code` (string) when the backend sends `{ code, message }`.
 * @param {Response} res
 */
export async function buildApiError(res) {
	const text = await res.text();
	let message = '';
	let code = '';
	try {
		const parsed = JSON.parse(text);
		const detail = parsed?.detail;
		if (typeof detail === 'string') {
			message = detail;
		} else if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
			if (typeof detail.message === 'string') message = detail.message;
			if (typeof detail.code === 'string') code = detail.code;
		}
	} catch {
		/* not JSON */
	}
	return Object.assign(new Error(message), { code, status: res.status });
}

/**
 * @param {string} path
 */
export async function apiDownload(path) {
	const token = await assessmentToken(baseUrl() + MODULE_PREFIX);
	const res = await fetch(baseUrl() + MODULE_PREFIX + path, { headers: { Authorization: `Bearer ${token}` } });
	if (!res.ok) throw await buildApiError(res);
	return res;
}

/**
 * @param {string} path
 * @param {RequestInit} [opts]
 */
export async function apiFetch(path, opts = {}) {
	const token = await assessmentToken(baseUrl() + MODULE_PREFIX);
	const url = `${baseUrl()}${MODULE_PREFIX}${path}`;
	const headers = {
		...(opts.headers || {}),
		Authorization: `Bearer ${token}`
	};
	// Bound list and progress reads including the JSON body. A long grade
	// transfer is a write and must not be retried if its result is uncertain.
	const controller = new AbortController();
	const timer = !opts.signal && (!opts.method || opts.method === 'GET')
		? setTimeout(() => controller.abort(), 30000)
		: undefined;
	try {
		const res = await fetch(url, { ...opts, headers, signal: opts.signal ?? controller.signal });
		if (!res.ok) throw await buildApiError(res);
		return await res.json();
	} finally {
		clearTimeout(timer);
	}
}

/**
 * @param {string} path
 * @param {FormData} formData
 * @param {Record<string, string>} [headers]
 */
export async function apiUpload(path, formData, headers = {}) {
	const token = await assessmentToken(baseUrl() + MODULE_PREFIX);
	const url = `${baseUrl()}${MODULE_PREFIX}${path}`;
	const res = await fetch(url, {
		method: 'POST',
		headers: { ...headers, Authorization: `Bearer ${token}` },
		body: formData
	});
	if (!res.ok) throw await buildApiError(res);
	return res.json();
}
