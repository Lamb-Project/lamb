import { apiJson } from './apiClient';
// End stalled Moodle calls without replaying a write. The UI can re-read the status.
/** @param {string} path @param {RequestInit} [options] */
async function request(path, options = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 45000);
    try {
        return await apiJson(path, {...options, signal:controller.signal});
    } finally {
        clearTimeout(timer);
    }
}

export const moodleStatus = () => request('/moodle/connection');
export const moodleConnectionSummary = () => request('/moodle/connection/summary');
/** @param {string|number} id */
export const moodleResult = id => request(`/moodle/results/${encodeURIComponent(id)}`);
/** @param {{token: string} | {passport: string}} credentials */
export const connectMoodle = credentials => request('/moodle/connection', {method:'POST', body:JSON.stringify(credentials)});
export const disconnectMoodle = () => request('/moodle/connection', {method:'DELETE'});
/** @param {boolean} advanced_mode */
export const setApprovalPreferences = advanced_mode => request('/moodle/approval-preferences', {method:'PUT', body:JSON.stringify({advanced_mode})});
/** @param {string|null} org */
const settingsUrl = org => '/admin/org-admin/settings/moodle' + (org ? `?org=${encodeURIComponent(org)}` : '');
/** @param {string|null} [org] */
export const getMoodleSettings = (org = null) => request(settingsUrl(org));
/** @param {Record<string,unknown>} settings @param {string|null} [org] */
export const configureMoodle = (settings, org = null) => request(settingsUrl(org), {method:'PUT', body:JSON.stringify(settings)});

/** @param {Blob} image */
export const connectMoodleQrImage = image => request('/moodle/connection/qr-image', {method:'POST', body:image, headers:{'Content-Type':'application/octet-stream'}});

/** @param {Blob} image @param {string} platform */
export const prepareMoodleQrCommand = (image, platform) => request('/moodle/connection/qr-command?platform=' + encodeURIComponent(platform), {method:'POST', body:image, headers:{'Content-Type':'application/octet-stream'}});
