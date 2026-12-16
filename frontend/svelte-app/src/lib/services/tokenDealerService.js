import { apiJson } from './apiClient';
/** @param {string|null} org */
const q = org => (org ? `?org=${encodeURIComponent(org)}` : '');
/** @param {string|null} org */
export const getTokenDealerSettings = org => apiJson('/admin/org-admin/settings/token-dealer' + q(org));
/**
 * @param {object} settings
 * @param {string|null} [org]
 */
export const saveTokenDealerSettings = (settings, org = null) =>
    apiJson('/admin/org-admin/settings/token-dealer' + q(org), {method:'PUT', body:JSON.stringify(settings)});
/** @param {string|null} org */
export const getTokenDealerUsage = org => apiJson('/admin/org-admin/token-dealer/usage' + q(org));
