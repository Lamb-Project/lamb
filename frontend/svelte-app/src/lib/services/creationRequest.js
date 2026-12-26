import { activeToken } from '$lib/session/team';
import { apiFetch } from '$lib/services/apiClient';

/** @typedef {{body?: string | FormData, headers?: Record<string, string>, signal?: AbortSignal}} CreationOptions */

// Retain only the digest and number of an unconfirmed save, never a document or token.
/** @type {Map<string, string>} */
const pending = new Map();

/** @param {BufferSource} bytes */
async function digest(bytes) {
    const data = await crypto.subtle.digest('SHA-256', bytes);
    return Array.from(new Uint8Array(data), n => n.toString(16).padStart(2, '0')).join('');
}

/**
 * @param {string} url
 * @param {CreationOptions} options
 */
async function signature(url, options) {
    const body = options.body;
    const entries = [];
    if (body instanceof FormData) {
        for (const [field, value] of body) {
            entries.push([field, typeof value === 'string' ? value : [value.name, await digest(await value.arrayBuffer())]]);
        }
    }
    const input = [url, options.headers?.Authorization, body instanceof FormData ? entries : body];
    return 'lamb:save:' + await digest(new TextEncoder().encode(JSON.stringify(input)));
}

/**
 * @param {string} key
 * @param {string | null} number
 */
function remember(key, number) {
    if (number) pending.set(key, number);
    else pending.delete(key);
    try {
        if (number) sessionStorage.setItem(key, number);
        else sessionStorage.removeItem(key);
    } catch { /* The in-memory key still protects this editor. */ }
}

/**
 * Send a creation twice at most. Retain the same number for a later explicit retry.
 * @param {string} url
 * @param {CreationOptions} options
 * @param {(value: Record<string, unknown>) => boolean} [accepted]
 */
export async function postCreation(url, options, accepted = () => true) {
    const key = await signature(url, options);
    let number = pending.get(key) ?? null;
    try { number ||= sessionStorage.getItem(key); } catch { /* Storage is optional. */ }
    number ||= crypto.randomUUID();
    remember(key, number);
    /** @type {Record<string, string>} */
    const headers = { ...options.headers, 'Idempotency-Key': number };
    for (let attempt = 0; attempt < 2; attempt++) {
        const auth = headers.Authorization;
        if (auth && auth !== 'Bearer ' + activeToken()) throw new Error('Workspace changed');
        let response;
        try {
            response = await apiFetch(url, { ...options, method: 'POST', headers });
            if (response.ok) {
                const result = await response.json();
                if (accepted(result)) {
                    remember(key, null);
                    return result;
                }
            } else if (response.status < 500 && response.status !== 408) {
                const error = await response.json().catch(() => ({}));
                if (!response.headers?.get?.('Retry-After')) remember(key, null);
                throw new Error(error.detail || error.error || 'Save refused');
            }
        } catch (error) {
            if (options.signal?.aborted || (response && !response.ok && response.status < 500 && response.status !== 408)) {
                throw error;
            }
        }
        options.signal?.throwIfAborted?.();
    }
    throw new Error('LAMB could not confirm the save. Try again. It will not create a second copy.');
}
