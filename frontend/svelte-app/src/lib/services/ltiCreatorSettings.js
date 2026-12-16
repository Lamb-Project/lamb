import { apiJson } from './apiClient';

/**
 * @typedef {{has_key:boolean, oauth_consumer_key?:string|null, enabled:boolean, launch_url?:string|null}} CreatorSettings
 * @typedef {{oauth_consumer_key:string, oauth_consumer_secret:string, enabled:boolean}} CreatorDraft
 */

/** @param {string|null} org */
function endpoint(org) {
    return '/admin/org-admin/settings/lti-creator' + (org ? '?org=' + encodeURIComponent(org) : '');
}

/** @param {string|null} org @param {AbortSignal} [signal] @returns {Promise<CreatorSettings>} */
export async function getCreatorSettings(org, signal) {
    const data = await apiJson(endpoint(org), { method: 'GET', cache: 'no-store', signal });
    if (typeof data?.has_key !== 'boolean') throw new Error('Could not read the LTI settings.');
    // Never populate the secret field from a response.
    return {
        has_key: data.has_key,
        oauth_consumer_key: data.oauth_consumer_key || '',
        launch_url: data.launch_url || '',
        enabled: data.enabled ?? true
    };
}

/** @param {string|null} org @param {CreatorDraft} draft */
export async function saveCreatorSettings(org, draft) {
    const { oauth_consumer_key, oauth_consumer_secret, enabled } = draft;
    await apiJson(endpoint(org), {
        method: 'PUT',
        body: JSON.stringify({
            oauth_consumer_key: oauth_consumer_key || undefined,
            oauth_consumer_secret: oauth_consumer_secret || undefined,
            enabled
        })
    });
}

/** @param {string|null} org */
export async function deleteCreatorSettings(org) {
    await apiJson(endpoint(org), { method: 'DELETE' });
}
