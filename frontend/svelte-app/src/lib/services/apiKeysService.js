import { apiJson, apiFetch } from '$lib/services/apiClient';

/** Personal API keys for the OpenAI-compatible API (#519). */
export const listApiKeys = () => apiJson('/api-keys');
/**
 * @typedef {{id: number, name: string}} KeyAssistant
 * @typedef {{id: number, key_prefix: string, label: string | null, status: string, created_at: number,
 *   expires_at: number | null, last_used_at: number | null, assistant_ids: number[]}} AccessKey
 */
/**
 * @param {string} label
 * @param {number | null} expiresInDays
 * @param {number[]} [assistantIds]
 */
export const createApiKey = (label, expiresInDays, assistantIds) => apiJson('/api-keys', {
	method: 'POST',
	body: JSON.stringify({ label: label || null, expires_in_days: expiresInDays || null,
		...(assistantIds ? { assistant_ids: assistantIds } : {}) })
});
/** The assistants a new key may open (access design of 13 December 2026, decision 2). */
export const listKeyAssistants = () => apiJson('/api-keys/assistants');
/** @param {number} id */
export const revokeApiKey = id => apiJson(`/api-keys/${encodeURIComponent(id)}`, { method: 'DELETE' });

/** Show the management page for existing keys even if new keys are unavailable. */
export async function apiKeysEnabled() {
	try { return (await apiFetch('/api-keys')).ok; } catch (_) { return false; }
}

/** @param {string | null | undefined} slug */
const orgQuery = slug => (slug ? `?org=${encodeURIComponent(slug)}` : '');
/** @param {string | null | undefined} slug */
export const getApiAccess = slug => apiJson(`/admin/org-admin/settings/api-access${orgQuery(slug)}`);
/**
 * @param {string | null | undefined} slug
 * @param {boolean} enabled
 */
export const setApiAccess = (slug, enabled) => apiJson(`/admin/org-admin/settings/api-access${orgQuery(slug)}`, {
	method: 'PUT', body: JSON.stringify({ api_access: enabled })
});
