import { apiJson } from '$lib/services/apiClient';

/** Outside sites and uploads in the student chat (access design of 13 December 2026, decisions 19, 20, 26, 33, 34). */
/**
 * @typedef {{extra_sites: string[], uploads_enabled: boolean, creator_uploads_enabled: boolean,
 *   upload_limit_bytes: number | null}} OrgMedia
 * @typedef {OrgMedia & {site_sites: string[], site_upload_limit_bytes: number,
 *   effective_upload_limit_bytes: number, max_upload_bytes: number}} MediaSettings
 */
/** @param {string | null} slug */
const orgQuery = slug => (slug ? `?org=${encodeURIComponent(slug)}` : '');
/** @param {string | null} slug */
export const getMedia = slug => apiJson(`/admin/org-admin/settings/media${orgQuery(slug)}`);
/**
 * @param {string | null} slug
 * @param {OrgMedia} settings
 */
export const setMedia = (slug, settings) => apiJson(`/admin/org-admin/settings/media${orgQuery(slug)}`, {
	method: 'PUT', body: JSON.stringify(settings)
});
/** @param {{sites: string[], upload_limit_bytes: number, max_upload_bytes: number}} settings */
export const setSiteMedia = settings => apiJson('/admin/org-admin/settings/media/site', {
	method: 'PUT', body: JSON.stringify(settings)
});
