import { isAxiosError } from 'axios';
import { get } from 'svelte/store';
import { _ } from '$lib/i18n';

export class LibraryImportError extends Error {}
export class LibraryPluginDenied extends LibraryImportError {}

function importWait(error: unknown): string | null {
    if (!isAxiosError(error) || error.response?.status !== 429) return null;
    const { headers, data } = error.response;
    const marker = headers?.['x-lamb-error'];
    let seconds: unknown;
    if (marker === 'library_import_limit' && headers?.['retry-after'] != null) {
        seconds = headers['retry-after'];
    } else if ((!marker || marker === 'library_import_limit') && typeof data?.detail === 'string') {
        // Browsers can hide both headers on cross-origin requests.
        seconds = /^Library import limit reached\. Retry in ([1-9]\d*) seconds\.$/.exec(data.detail)?.[1];
    }
    return typeof seconds === 'string' && /^[1-9]\d*$/.test(seconds)
        && Number.isSafeInteger(Number(seconds)) ? seconds : null;
}

/** Keep all other network and API errors intact for the caller. */
export async function importResponse<T>(request: Promise<{ data: T }>, plugin: string | null): Promise<T> {
    try {
        return (await request).data;
    } catch (error) {
        const seconds = importWait(error);
        if (seconds) {
            throw new LibraryImportError(get(_)('libraryPlugins.rateLimit', { values: { seconds } }));
        }
        if (!plugin || !isPluginDenied(error)) throw error;
        throw new LibraryPluginDenied(get(_)('libraryPlugins.denied', { values: { plugin } }));
    }
}

/** A different access failure must retain its own message. */
export function isPluginDenied(error: unknown): boolean {
    if (!isAxiosError(error) || error.response?.status !== 403) return false;
    const { headers, data } = error.response;
    // Some deployments do not expose custom response headers to the browser.
    return headers?.['x-lamb-error'] === 'library_plugin_denied'
        || (typeof data?.detail === 'string' && data.detail.includes('allowed_import_plugins'));
}
