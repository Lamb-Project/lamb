import { apiFetch } from '$lib/services/apiClient';

// All admin endpoints route through apiFetch so an expired token triggers a
// global session reset + redirect, instead of a generic "Failed to fetch"
// banner that would otherwise force the admin to manually reload. (#352, M16)

/**
 * @param {string} path
 * @param {string} token
 * @param {RequestInit} [init]
 * @returns {Promise<any>}
 */
async function jsonRequest(path, token, init = {}) {
	const response = await apiFetch(path, {
		token,
		headers: { 'Content-Type': 'application/json' },
		...init,
	});
	if (!response.ok) {
		// Tolerate non-JSON 5xx responses (Caddy/proxy HTML) instead of throwing
		// the misleading "Failed to fetch" that the bare .json() path produced.
		let detail;
		try {
			const err = await response.json();
			detail = err?.error || err?.detail;
		} catch (_) { /* not JSON */ }
		throw new Error(detail || `Request failed (${response.status})`);
	}
	return response.json();
}

/**
 * Fetch the current user's profile (resource overview)
 * @param {string} token
 * @returns {Promise<any>}
 */
export async function getMyProfile(token) {
	return jsonRequest('/user/profile', token, { method: 'GET' });
}

/**
 * Fetch a specific user's profile (admin/org-admin)
 * @param {string} token
 * @param {number} userId
 * @returns {Promise<any>}
 */
export async function getUserProfile(token, userId) {
	return jsonRequest(`/admin/users/${userId}/profile`, token, { method: 'GET' });
}

/**
 * Disable a user account
 * @param {string} token
 * @param {number} userId
 * @returns {Promise<any>}
 */
export async function disableUser(token, userId) {
	return jsonRequest(`/admin/users/${userId}/disable`, token, { method: 'PUT' });
}

/**
 * Enable a user account
 * @param {string} token
 * @param {number} userId
 * @returns {Promise<any>}
 */
export async function enableUser(token, userId) {
	return jsonRequest(`/admin/users/${userId}/enable`, token, { method: 'PUT' });
}

/**
 * Disable multiple user accounts
 * @param {string} token
 * @param {number[]} userIds
 * @returns {Promise<any>}
 */
export async function disableUsersBulk(token, userIds) {
	return jsonRequest('/admin/users/disable-bulk', token, {
		method: 'POST',
		body: JSON.stringify({ user_ids: userIds }),
	});
}

/**
 * Enable multiple user accounts
 * @param {string} token
 * @param {number[]} userIds
 * @returns {Promise<any>}
 */
export async function enableUsersBulk(token, userIds) {
	return jsonRequest('/admin/users/enable-bulk', token, {
		method: 'POST',
		body: JSON.stringify({ user_ids: userIds }),
	});
}

/**
 * The organization-admin path of a bulk action: only users of that organization,
 * never the admin themselves. A system admin managing another organization passes its slug.
 * @param {'enable' | 'disable'} action
 * @param {string} token
 * @param {number[]} userIds
 * @param {string | null} [orgSlug]
 * @returns {Promise<any>}
 */
function orgUsersBulk(action, token, userIds, orgSlug = null) {
	const query = orgSlug ? `?org=${encodeURIComponent(orgSlug)}` : '';
	return jsonRequest(`/admin/org-admin/users/${action}-bulk${query}`, token, {
		method: 'POST',
		body: JSON.stringify({ user_ids: userIds }),
	});
}

/**
 * Disable multiple users of one organization (organization admin)
 * @param {string} token
 * @param {number[]} userIds
 * @param {string | null} [orgSlug]
 * @returns {Promise<any>}
 */
export async function disableOrgUsersBulk(token, userIds, orgSlug = null) {
	return orgUsersBulk('disable', token, userIds, orgSlug);
}

/**
 * Enable multiple users of one organization (organization admin)
 * @param {string} token
 * @param {number[]} userIds
 * @param {string | null} [orgSlug]
 * @returns {Promise<any>}
 */
export async function enableOrgUsersBulk(token, userIds, orgSlug = null) {
	return orgUsersBulk('enable', token, userIds, orgSlug);
}

/**
 * Check user dependencies (assistants and knowledge bases)
 * @param {string} token
 * @param {number} userId
 * @returns {Promise<any>}
 */
export async function checkUserDependencies(token, userId) {
	return jsonRequest(`/admin/users/${userId}/dependencies`, token, { method: 'GET' });
}

/**
 * Delete a disabled user (must have no dependencies)
 * @param {string} token
 * @param {number} userId
 * @returns {Promise<any>}
 */
export async function deleteUser(token, userId) {
	return jsonRequest(`/admin/users/${userId}`, token, { method: 'DELETE' });
}

/**
 * The Creator option excludes both system administrators and LTI Creators.
 * Send all three criteria together so the counts describe the entire directory.
 * @param {string} token
 * @param {{page: number, limit: number, sortBy: string, order: string, search: string,
 *   type: string, enabled: string, organization: string}} options
 * @param {AbortSignal} [signal]
 */
export function getUsers(token, options, signal) {
	const { page, limit, sortBy, order, search, type, enabled, organization } = options;
	const query = new URLSearchParams({
		limit: String(limit),
		offset: String((page - 1) * limit),
		sort_by: sortBy === 'organization.name' ? 'organization' : sortBy,
		sort_order: order
	});
	if (search.trim()) query.set('search', search.trim());
	if (organization) query.set('organization_id', organization);
	if (enabled !== '') query.set('enabled', enabled);
	switch (type) {
		case 'creator':
			query.set('role', 'user');
			query.set('user_type', 'creator');
			query.set('auth_provider', 'non_lti');
			break;
		case 'lti_creator': query.set('auth_provider', type); break;
		case 'admin': query.set('role', type); break;
		case 'end_user': query.set('user_type', type); break;
	}
	return jsonRequest('/admin/users/list?' + query, token, { signal });
}
