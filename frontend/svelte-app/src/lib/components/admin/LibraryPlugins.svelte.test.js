import { afterEach, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/svelte';
import { addMessages, init, locale, waitLocale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import Plugins from './LibraryPlugins.svelte';
import { apiJson } from '$lib/services/apiClient';
import es from '$lib/locales/es.json';
import ca from '$lib/locales/ca.json';
import eu from '$lib/locales/eu.json';
import { LibraryImportError, LibraryPluginDenied, importResponse, isPluginDenied } from '$lib/utils/libraryPluginError';

vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));
for (const [lang, text] of Object.entries({ en, es, ca, eu })) addMessages(lang, text);
init({ initialLocale: 'en', fallbackLocale: 'en' });
const mockApi = vi.mocked(apiJson);
const labels = en.libraryPlugins;
afterEach(() => { cleanup(); vi.resetAllMocks(); });
const check = () => fireEvent.click(screen.getByRole('button', { name: labels.check }));

const modes = /** @type {const} */ (['blocked', 'invalid', 'restricted', 'inherited']);
for (const mode of modes) {
    it('shows effective names and the ' + mode + ' policy on request', async () => {
        const plugins = ['restricted', 'inherited'].includes(mode) ? ['simple_import', 'url_import'] : [];
        mockApi.mockResolvedValue({ plugins, plugin_policy: mode });
        render(Plugins, { orgSlug: 'one & two' });
        expect(apiJson).not.toHaveBeenCalled();
        await check();
        expect(mockApi.mock.calls[0][0]).toBe('/admin/org-admin/settings/library-plugins?org=one%20%26%20two');
        expect(await screen.findByText(labels[mode])).toBeInTheDocument();
        expect(screen.queryAllByRole('listitem').map(n => n.textContent)).toEqual(plugins);
    });
}

it('handles an empty intersection, then removes the stale result on refresh failure', async () => {
    mockApi.mockResolvedValueOnce({ plugins: [], plugin_policy: 'restricted' })
        .mockRejectedValueOnce(new Error('private-service-error'));
    render(Plugins);
    await check();
    expect(mockApi.mock.calls[0][0]).toBe('/admin/org-admin/settings/library-plugins');
    expect(await screen.findByText(labels.empty)).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: labels.refresh }));
    expect(await screen.findByRole('alert')).toHaveTextContent(labels.unavailable);
    expect(screen.queryByText(labels.empty)).toBeNull();
    expect(document.body.textContent).not.toContain('private-service-error');
});

it('drops a late reply when switching organizations', async () => {
    /** @type {(value: unknown) => void} */
    let finish = () => { throw new Error('Pending request was not created'); };
    mockApi.mockReturnValueOnce(new Promise(resolve => { finish = value => resolve(value); }))
        .mockResolvedValueOnce({ plugin_policy: 'blocked', plugins: [] });
    const view = render(Plugins, { orgSlug: 'one' });
    await check();
    const signal = mockApi.mock.calls[0][1]?.signal;
    await view.rerender({ orgSlug: 'two' });
    expect(signal?.aborted).toBe(true);
    await check();
    finish({ plugin_policy: 'restricted', plugins: ['old_school_plugin'] });
    expect(await screen.findByText(labels.blocked)).toBeInTheDocument();
    expect(screen.queryByText('old_school_plugin')).toBeNull();
});

it('keeps a failed check distinct from an administrator decision', async () => {
    mockApi.mockResolvedValue({ plugins: [], plugin_policy: 'other' });
    render(Plugins);
    await check();
    expect(await screen.findByRole('alert')).toHaveTextContent(labels.unavailable);
    expect(screen.queryByText(labels.blocked)).toBeNull();
});

it('distinguishes a plugin denial from other permissions and service errors', () => {
    /** @param {number} status @param {Record<string, string>} headers */
    const error = (status, headers, detail = '') => ({ isAxiosError: true, response: { status, headers, data: { detail } } });
    const headers = { 'x-lamb-error': 'library_plugin_denied' };
    expect(isPluginDenied(error(403, headers))).toBe(true);
    expect(isPluginDenied(error(403, {}, "Import plugin 'x' is disabled. Check allowed_import_plugins."))).toBe(true);
    expect(isPluginDenied(error(403, {}, 'Library not accessible'))).toBe(false);
    expect(isPluginDenied(error(502, headers))).toBe(false);
    expect(isPluginDenied(null)).toBe(false);
});

for (const [lang, text] of Object.entries({ en, es, ca, eu })) {
    it('includes the selected plugin in the ' + lang + ' message', async () => {
        locale.set(lang);
        await waitLocale(lang);
        try {
            for (const plugin of ['simple_import', 'markitdown_import', 'url_import', 'youtube_transcript_import']) {
                const rejected = Promise.reject({ isAxiosError: true, response: {
                    status: 403, headers: { 'x-lamb-error': 'library_plugin_denied' }
                } });
                const error = await importResponse(rejected, plugin).catch(e => e);
                expect(error).toBeInstanceOf(LibraryPluginDenied);
                expect(error.message).toBe(text.libraryPlugins.denied.replace('{plugin}', plugin));
            }
        } finally { locale.set('en'); }
    });
}

for (const [lang, text] of Object.entries({ en, es, ca, eu })) {
    it('shows the server wait for uploads and ZIP imports in ' + lang, async () => {
        locale.set(lang);
        await waitLocale(lang);
        try {
            for (const plugin of ['simple_import', 'url_import', 'youtube_transcript_import', null]) {
                for (const response of [
                    { status: 429, headers: { 'x-lamb-error': 'library_import_limit', 'retry-after': '127' } },
                    { status: 429, data: { detail: 'Library import limit reached. Retry in 127 seconds.' } },
                ]) {
                    const rejected = Promise.reject({ isAxiosError: true, response });
                    const error = await importResponse(rejected, plugin).catch(e => e);
                    expect(error).toBeInstanceOf(LibraryImportError);
                    expect(error.message).toBe(text.libraryPlugins.rateLimit.replace('{seconds}', '127'));
                }
            }
        } finally { locale.set('en'); }
    });
}

it('keeps unrelated responses and malformed wait times intact', async () => {
    const marker = { 'x-lamb-error': 'library_import_limit' };
    for (const response of [
        { status: 429, headers: { 'retry-after': '23' } },
        { status: 503, headers: { ...marker, 'retry-after': '12' } },
        ...['', '0', '-1', '01', '3.2', '1e3', '2text', '9007199254740993'].map(wait =>
            ({ status: 429, headers: { ...marker, 'retry-after': wait } })),
        { status: 429, data: { detail: 'Library import limit reached. Retry in 12 seconds. More' } },
    ]) {
        const error = { isAxiosError: true, response };
        await expect(importResponse(Promise.reject(error), null)).rejects.toBe(error);
    }
});

it('returns successful content and preserves other failures', async () => {
    const data = { item_id: 'accepted' };
    const error = new Error('library unavailable');
    await expect(importResponse(Promise.resolve({ data }), 'simple_import')).resolves.toBe(data);
    await expect(importResponse(Promise.reject(error), 'simple_import')).rejects.toBe(error);
});
