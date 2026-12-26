import { getLambApiUrl } from '$lib/config';
import { apiFetch } from '$lib/services/apiClient';
import { getItem } from '$lib/services/libraryService';

type Item = Awaited<ReturnType<typeof getItem>>;
type Link = { kind: 'original' | 'markdown'; path: string; filename: string };
export type DocumentDetails = { item: Item; links: Link[] };

const validId = /^[a-zA-Z0-9_-]+$/;

/** Use only the selected item's local paths. Metadata can contain arbitrary source URLs. */
export async function documentDetails(orgId: number, library: string, id: string): Promise<DocumentDetails> {
    if (!Number.isSafeInteger(orgId) || orgId < 1 || !validId.test(library) || !validId.test(id)) {
        throw new Error('Invalid library reference');
    }
    const item = await getItem(library, id);
    if (item.id !== id || item.status !== 'ready') throw new Error('Item unavailable');
    const links: Link[] = [];
    const base = '/docs/' + orgId + '/' + library + '/' + id;
    const values = (item.metadata as { permalinks?: Record<string, unknown> } | undefined)?.permalinks;
    if (item.permalink_base !== base || !values) return { item, links };

    if (values.full_markdown === base + '/content/full.md') {
        links.push({ kind: 'markdown', path: base + '/content/full.md', filename: id + '.md' });
    }
    const name = item.original_filename;
    if (name && name !== '.' && !name.includes('..') && !/[/\\\u0000-\u001f\u007f]/.test(name)
        && values.original === base + '/original/' + name) {
        links.push({ kind: 'original', path: base + '/original/' + encodeURIComponent(name), filename: name });
    }
    return { item, links };
}

/** The bytes of a figure. An img element cannot attach the Creator bearer token. */
export async function figureImage(orgId: number, library: string, id: string, name: string, signal: AbortSignal) {
    if (!Number.isSafeInteger(orgId) || !validId.test(library) || !validId.test(id)) throw new Error('Invalid reference');
    const path = '/docs/' + orgId + '/' + library + '/' + id + '/content/images/' + encodeURIComponent(name);
    const response = await apiFetch(new URL(getLambApiUrl(path), window.location.origin).href, { signal, redirect: 'error' });
    if (!response.ok) throw new Error('Image unavailable');
    return response.blob();
}

/** A plain anchor cannot attach the Creator bearer token. Keep it out of the URL. */
export async function downloadDocument(link: Link, signal: AbortSignal) {
    if (!/^\/docs\/[1-9]\d*\/[\w-]+\/[\w-]+\/(content\/full\.md|original\/[^/]+)$/.test(link.path)) {
        throw new Error('Invalid document path');
    }
    const url = new URL(getLambApiUrl(link.path), window.location.origin);
    const response = await apiFetch(url.href, { signal, redirect: 'error' });
    if (!response.ok) throw new Error('Download failed');
    const content = await response.blob();
    if (signal.aborted) return;
    const download = document.createElement('a');
    download.href = URL.createObjectURL(content.slice(0, content.size, 'application/octet-stream'));
    download.download = link.filename;
    document.body.appendChild(download);
    try {
        download.click();
    } finally {
        download.remove();
        URL.revokeObjectURL(download.href);
    }
}
