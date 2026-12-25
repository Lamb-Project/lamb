import { afterEach, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import Details from './LibraryItemDetails.svelte';
import { documentDetails, downloadDocument } from '$lib/services/libraryDocument';

const { getItem, apiFetch } = vi.hoisted(() => ({ getItem: vi.fn(), apiFetch: vi.fn() }));
vi.mock('$lib/services/libraryService', () => ({ getItem }));
vi.mock('$lib/services/apiClient', () => ({ apiFetch }));
addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });
const labels = en.libraryDocument;
const props = { libraryId: 'lib', itemId: 'one', organizationId: 7 };
const base = '/docs/7/lib/one';
const item = {
    id: 'one', status: 'ready', original_filename: 'First reading.txt', content_type: 'text/plain',
    import_plugin: 'simple_import', page_count: 2, image_count: 0, permalink_base: base,
    source_url: 'private-source', import_params: { key: 'secret' },
    metadata: { permalinks: { original: base + '/original/First reading.txt', full_markdown: base + '/content/full.md' } }
};
afterEach(() => { cleanup(); vi.resetAllMocks(); vi.restoreAllMocks(); });

it('displays selected metadata including zero counts and only local links', async () => {
    getItem.mockResolvedValue(item);
    render(Details, props);
    expect(await screen.findByText('simple_import')).toBeInTheDocument();
    expect(screen.getByText('0')).toBeInTheDocument();
    expect(screen.getByText(base + '/original/First%20reading.txt')).toBeInTheDocument();
    expect(screen.getByText(base + '/content/full.md')).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/secret|private-source/);
    expect(apiFetch).not.toHaveBeenCalled();
});

it('names the pages where no text could be read', async () => {
    getItem.mockResolvedValue({ ...item, metadata: { ...item.metadata, pages_without_text: [2, 5, 'x'] } });
    render(Details, props);
    expect(await screen.findByText(labels.pagesWithoutText.replace('{pages}', '2, 5'))).toBeInTheDocument();
});

it('lets a failed read retry without revealing upstream errors', async () => {
    getItem.mockRejectedValueOnce(new Error('secret')).mockResolvedValueOnce(item);
    render(Details, props);
    expect(await screen.findByRole('alert')).toHaveTextContent(labels.failure);
    expect(document.body.textContent).not.toContain('secret');
    await fireEvent.click(screen.getByRole('button', { name: labels.retry }));
    expect(await screen.findByText('simple_import')).toBeInTheDocument();
    expect(getItem).toHaveBeenCalledTimes(2);
});

it('ignores a late response for the previous item', async () => {
    let finish!: (data: unknown) => void;
    getItem.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
        .mockResolvedValueOnce({ ...item, id: 'two', original_filename: 'Other.txt' });
    const view = render(Details, props);
    await view.rerender({ ...props, itemId: 'two' });
    expect(await screen.findByText('Other.txt')).toBeInTheDocument();
    finish(item);
    await Promise.resolve();
    await Promise.resolve();
    expect(screen.queryByText('First reading.txt')).toBeNull();
    expect(screen.getByText(labels.none)).toBeInTheDocument();
});

for (const path of ['https://outside.invalid/a', '/docs/8/lib/one', '/docs/7/lib/two', '/docs/7/other/one']) {
    it('refuses mismatched metadata at ' + path, async () => {
        getItem.mockResolvedValue({ ...item, metadata: { permalinks: {
            original: path + '/original/First reading.txt', full_markdown: path + '/content/full.md'
        } } });
        render(Details, props);
        expect(await screen.findByText(labels.none)).toBeInTheDocument();
        expect(screen.queryByRole('button')).toBeNull();
        expect(apiFetch).not.toHaveBeenCalled();
    });
}

it('rejects invalid IDs before requesting metadata and ignores unrelated results', async () => {
    await expect(documentDetails(7, '../lib', 'one')).rejects.toThrow();
    expect(getItem).not.toHaveBeenCalled();
    getItem.mockResolvedValue(item);
    await expect(documentDetails(7, 'lib', 'two')).rejects.toThrow();
});

it('keeps literal spaces, accents and URL delimiters in an original filename', async () => {
    const name = 'Lliçó #3? 25%.txt';
    getItem.mockResolvedValue({ ...item, original_filename: name,
        metadata: { permalinks: { original: base + '/original/' + name } } });
    const details = await documentDetails(7, 'lib', 'one');
    expect(details.links).toEqual([{
        kind: 'original', path: base + '/original/Lli%C3%A7%C3%B3%20%233%3F%2025%25.txt', filename: name
    }]);
});

it('disallows a foreign download target', async () => {
    const link = { kind: 'original' as const, path: 'https://outside.invalid/some-file', filename: 'name' };
    await expect(downloadDocument(link, new AbortController().signal)).rejects.toThrow();
    expect(apiFetch).not.toHaveBeenCalled();
});

it('keeps bearer credentials out of downloads and handles a denied read', async () => {
    getItem.mockResolvedValue(item);
    apiFetch.mockResolvedValue({ ok: false });
    render(Details, props);
    await fireEvent.click(await screen.findByRole('button', { name: labels.markdown }));
    expect(await screen.findByRole('alert')).toHaveTextContent(labels.downloadError);
    const [url, options] = apiFetch.mock.calls[0];
    expect(url).toBe(window.location.origin + base + '/content/full.md');
    expect(options.redirect).toBe('error');
});

it('aborts an unfinished download when the viewer closes', async () => {
    getItem.mockResolvedValue(item);
    apiFetch.mockReturnValue(new Promise(() => {}));
    const view = render(Details, props);
    await fireEvent.click(await screen.findByRole('button', { name: labels.original }));
    const signal = apiFetch.mock.calls[0][1].signal;
    expect(signal.aborted).toBe(false);
    view.unmount();
    expect(signal.aborted).toBe(true);
});
