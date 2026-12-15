import { getApiUrl } from '$lib/config';
import { activeToken } from '$lib/session/team';

export type Page = { title: string; text: string };
export type Draft = { name: string; pages: Page[] };
export type Limits = {
    max_pages: number; max_page_tokens: number; max_page_chars: number; max_total_chars: number;
};
export type Summary = {
    name: string; id: string; is_owner: boolean; is_shared: boolean;
    owner_name: string; revision: number; page_count: number;
};
export type Book = Summary & Draft;
export type Shelf = { items: Summary[]; limits: Limits; total: number; page: number; per_page: number };

export class NotepadError extends Error {
    constructor(readonly status: number, readonly overTokens = false) {
        super('Notepad request failed');
    }
}

type Dict = Record<string, unknown>;
function obj(value: unknown): value is Dict {
    return !!value && typeof value === 'object' && !Array.isArray(value);
}
function natural(value: unknown, min = 0): value is number {
    return typeof value === 'number' && Number.isSafeInteger(value) && value >= min;
}
function summary(row: unknown): row is Summary {
    return obj(row) && typeof row.id === 'string' && /^[a-f0-9]{32}$/.test(row.id)
        && typeof row.name === 'string' && typeof row.owner_name === 'string'
        && typeof row.is_owner === 'boolean' && typeof row.is_shared === 'boolean'
        && natural(row.revision, 1) && natural(row.page_count);
}
function book(data: unknown): Book {
    if (obj(data) && Array.isArray(data.pages) && data.pages.length === data.page_count
        && data.pages.every(p => obj(p) && typeof p.title === 'string' && typeof p.text === 'string')
        && summary(data)) return data as Book;
    throw new NotepadError(502);
}

async function request(path: string, method: string, body?: unknown, signal?: AbortSignal): Promise<unknown> {
    const token = activeToken();
    if (!token) throw new NotepadError(401);
    const response = await fetch(getApiUrl('/notepads' + path), {
        signal, method, cache: 'no-store',
        headers: { Authorization: 'Bearer ' + token, ...(body ? { 'Content-Type': 'application/json' } : {}) },
        body: body ? JSON.stringify(body) : undefined
    });
    if (response.status === 204 && method === 'DELETE') return null;
    const value: unknown = await response.json().catch(() => null);
    if (!response.ok) {
        const tooLong = obj(value) && typeof value.detail === 'string' && value.detail.endsWith(' tokens.');
        throw new NotepadError(response.status, tooLong);
    }
    if (!value || method === 'DELETE') throw new NotepadError(502);
    return value;
}

export async function listBooks(search = '', page = 1, signal?: AbortSignal): Promise<Shelf> {
    const params = new URLSearchParams({ search, page: String(page), per_page: '20' });
    const data = await request('?' + params, 'GET', undefined, signal);
    if (obj(data) && Array.isArray(data.items) && data.items.every(summary) && natural(data.total)
        && data.page === page && data.per_page === 20 && data.items.length <= 20 && data.items.length <= data.total
        && obj(data.limits) && natural(data.limits.max_pages, 1) && natural(data.limits.max_page_tokens, 1)
        && natural(data.limits.max_page_chars, 1) && natural(data.limits.max_total_chars, 1)) return data as Shelf;
    throw new NotepadError(502);
}

export async function openBook(id: string, signal?: AbortSignal) {
    const result = book(await request('/' + encodeURIComponent(id), 'GET', undefined, signal));
    if (result.id !== id) throw new NotepadError(502);
    return result;
}

export async function saveBook(draft: Draft, saved: Book | null) {
    const body = { name: draft.name, pages: draft.pages.map(({title,text}) => ({title,text})) };
    if (!saved) return book(await request('', 'POST', body));
    const updated = book(await request('/' + saved.id, 'PUT', { ...body, revision: saved.revision }));
    if (updated.id !== saved.id || updated.revision <= saved.revision) throw new NotepadError(502);
    return updated;
}

export async function shareBook(saved: Book) {
    const updated = book(await request('/' + saved.id + '/sharing', 'PUT', {
        revision: saved.revision, is_shared: !saved.is_shared
    }));
    if (updated.id !== saved.id || updated.is_shared === saved.is_shared || updated.revision <= saved.revision)
        throw new NotepadError(502);
    return updated;
}

export async function deleteBook(saved: Book) {
    await request('/' + saved.id + '?revision=' + saved.revision, 'DELETE');
}

export function problem(draft: Draft) {
    if (!draft.name.trim()) return { message: 'notepads.nameRequired', index: -1 };
    const seen = new Set<string>();
    for (const [index, page] of draft.pages.entries()) {
        const title = page.title.trim().normalize('NFC').toLowerCase();
        if (!title || seen.has(title) || /[{}]/u.test(title) || /^\p{Decimal_Number}+$/u.test(title))
            return { message: 'notepads.invalidTitle', index };
        if (!page.text.trim()) return { message: 'notepads.invalidText', index };
        seen.add(title);
    }
    return null;
}
