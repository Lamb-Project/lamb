import { activeToken, workspace, leaveTeam } from '$lib/session/team';
/**
 * Centralized API client for LAMB.
 *
 * Provides a single source of truth for:
 * - Bearer token attachment for the active workspace
 * - A 401 ends only the session that sent the request (#352, #353).
 *
 * Two transports are exported so existing services can migrate without a
 * fetch ↔ axios rewrite:
 *
 *   - `apiFetch(path, options)` — fetch-based, returns Response
 *   - `apiJson(path, options)`  — fetch-based, parses JSON, throws on !ok
 *   - `apiAxios`                — axios instance with the same 401 interceptor
 *
 * Two auth-related extra options on top of standard `RequestInit`:
 *   - `skipAuth`  — disable token auto-attach AND 401 redirect (login/signup)
 *   - `token`     — use this token instead of the stored one (e.g. LTI bootstrap)
 */

import axios from 'axios';
import { browser } from '$app/environment';
import { goto } from '$app/navigation';
import { base } from '$app/paths';
import { getApiUrl } from '$lib/config';

// Guard against re-entrant redirects: if a page has many concurrent in-flight
// requests and they all 401 at once, only fire one redirect.
let redirectFor = '';

/** @returns {string} */
function getStoredToken() {
	return browser ? (activeToken() || '') : '';
}

/** @param {unknown} header */
function bearer(header) {
	return typeof header === 'string' ? /^Bearer\s+(.+)$/i.exec(header)?.[1] || '' : '';
}

/**
 * Match the credentials actually sent. The stored token can change during
 * an account switch, even while the logout dependencies are loading.
 * @param {string} token
 */
async function handleUnauthorized(token) {
	if (!browser || !token || token !== getStoredToken() || redirectFor === token) return;
	if (workspace) { leaveTeam(); return; }
	redirectFor = token;
	try {
		try {
			const { takeoverReturn, returnFromTakeover, returningFromTakeover } = await import('$lib/session/takeover');
			if (token !== getStoredToken()) return;
			if (takeoverReturn() || returningFromTakeover()) {
				await returnFromTakeover(false);
				return;
			}
		} catch (error) {
			console.error('Failed to return from takeover during 401 handling', error);
		}

		const { clearCurrentSession } = await import('$lib/session/sessionManager');
		if (token !== getStoredToken()) return;
		clearCurrentSession();
		if (!getStoredToken()) await goto(`${base}/`, { replaceState: true });
	} catch (error) {
		console.error('Failed to end the expired session', error);
	} finally {
		if (redirectFor === token) redirectFor = '';
	}
}

/**
 * @typedef {RequestInit & { skipAuth?: boolean, token?: string }} ApiFetchOptions
 */

/**
 * Centralized fetch with bearer-token attachment and global 401 handling.
 *
 * @param {string} path - API path (e.g. '/creator/assistants') or full URL
 * @param {ApiFetchOptions} [options]
 * @returns {Promise<Response>}
 */
export async function apiFetch(path, options = {}) {
	const { skipAuth, token: explicitToken, headers: rawHeaders, ...fetchOptions } = options;
	const headers = new Headers(rawHeaders || {});

	let tokenForRequest = '';
	if (!skipAuth) {
		tokenForRequest = workspace?.token || explicitToken || getStoredToken();
		if (tokenForRequest && (workspace || !headers.has('Authorization'))) {
			headers.set('Authorization', `Bearer ${tokenForRequest}`);
		}
	}

	const url = path.startsWith('http') ? path : getApiUrl(path);
	const res = await fetch(url, { ...fetchOptions, headers });

	if (res.status === 401 && !skipAuth) {
		const sent = bearer(headers.get('Authorization'));
		if (sent && sent === getStoredToken()) {
			await handleUnauthorized(sent);
			throw new Error('Session expired. Returning to login.');
		}
	}

	return res;
}

/**
 * JSON convenience wrapper. Throws on non-OK with the parsed `detail` or
 * `error` field as the message. Use this for the common case of JSON
 * request → JSON response endpoints.
 *
 * @param {string} path
 * @param {ApiFetchOptions} [options]
 * @returns {Promise<any>}
 */
export async function apiJson(path, options = {}) {
	const headers = new Headers(options.headers || {});
	if (!headers.has('Content-Type') && options.body && typeof options.body === 'string') {
		headers.set('Content-Type', 'application/json');
	}
	const res = await apiFetch(path, { ...options, headers });

	if (!res.ok) {
		let detail = `API error (${res.status})`;
		try {
			const err = await res.json();
			detail = err?.detail || err?.error || detail;
		} catch (_) { /* response wasn't JSON */ }
		throw new Error(detail);
	}

	// 204 No Content
	if (res.status === 204) return null;

	const text = await res.text();
	if (!text) return null;
	try {
		return JSON.parse(text);
	} catch (e) {
		throw new Error('Invalid JSON response from server');
	}
}

/**
 * Shared axios instance for legacy services (knowledgeBaseService,
 * assistantService, analyticsService, libraryService, templateService).
 *
 * - Auto-attaches the bearer token via a request interceptor (services no
 *   longer need to thread the token through manually, though they may still
 *   pass `Authorization` in headers and that takes precedence).
 * - On 401 with a stored token, clears the session and redirects to login —
 *   same global recovery as `apiFetch` (#352, M1/M2/M3).
 *
 * Use this instead of importing axios directly so 401 handling is consistent.
 */
export const apiAxios = axios.create();

apiAxios.interceptors.request.use((config) => {
	const headers = config.headers || {};
	if (workspace || (!headers.Authorization && !headers.authorization)) {
		const token = getStoredToken();
		if (token) {
			// axios v1 accepts header mutation either way; keep the case used
			// elsewhere in this codebase.
			config.headers = config.headers || {};
			config.headers.Authorization = `Bearer ${token}`;
		}
	}
	return config;
});

apiAxios.interceptors.response.use(
	(response) => response,
	async (error) => {
		const headers = error?.config?.headers ?? error?.response?.config?.headers;
		const sent = bearer(headers?.get?.('Authorization') ?? headers?.Authorization ?? headers?.authorization);
		if (error?.response?.status === 401 && sent && sent === getStoredToken()) {
			await handleUnauthorized(sent);
			throw new Error('Session expired. Returning to login.');
		}
		throw error;
	}
);

