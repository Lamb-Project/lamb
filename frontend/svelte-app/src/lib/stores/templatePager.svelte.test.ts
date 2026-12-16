import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiJson } from '$lib/services/apiClient';
import { AssistantPromptPager, TemplatePager } from './templatePager.svelte';

vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));
const read = vi.mocked(apiJson);

function page(path: string, count = 1001) {
    const url = new URL(path, 'https://test.invalid');
    const params = url.searchParams;
    const search = params.get('search');
    const personal = url.pathname.endsWith('/list');
    const limit = Number(params.get('limit'));
    const offset = Number(params.get('offset'));
    const data = Array.from({ length: Math.min(limit, Math.max(0, count - offset)) }, (_, i) => ({
        id: offset + i + 1, name: (search || 'Test') + (offset + i + 1), updated_at: 1700000000,
        description: null, owner_name: null, system_prompt: 'One', prompt_template: '{user_input}',
        is_shared: !personal, is_owner: personal
    }));
    return {
        success: true, data, filters_applied: search ? { search } : {},
        sort: { field: params.get('sort_by'), order: params.get('sort_order') },
        pagination: { offset, limit, total: count, page: offset / limit + 1, total_pages: Math.ceil(count / limit) }
    };
}

afterEach(() => {
    vi.resetAllMocks();
    vi.useRealTimers();
});

describe('assistant prompt import', () => {
    it('uses the owner listing and accepts nullable fields', async () => {
        read.mockImplementation(async url => {
            const response = page(url, 111);
            return { ...response, data: response.data.map(({id, name}) => ({
                id, name, description: null, system_prompt: null, prompt_template: '{user_input}'
            })) };
        });
        const list = new AssistantPromptPager();
        await list.change({ page: 12, search: 'my course' });
        expect(list.items[0].id).toBe(111);
        const url = new URL(read.mock.calls[0][0], 'https://test.invalid');
        expect(url.pathname).toBe('/assistant/get_assistants');
        expect(url.searchParams.get('offset')).toBe('110');
        expect(url.searchParams.get('search')).toBe('my course');
        expect(url.searchParams.has('owner')).toBe(false);
        expect(url.searchParams.has('organization_id')).toBe(false);
    });

    it('refuses to preview a row without the actual prompt fields', async () => {
        read.mockImplementation(async url => ({ ...page(url, 1), data: [{ id: 1, name: 'Incomplete' }] }));
        const list = new AssistantPromptPager();
        await list.refresh();
        expect(list.error).toBe('read');
        expect(list.items).toEqual([]);
    });
});

describe('TemplatePager', () => {
    it('sends paging, search and sort to the requested collection', async () => {
        read.mockImplementation(async url => page(url));
        const list = new TemplatePager();
        await list.refresh();
        expect(list.pages).toBe(101);
        await list.change({ page: 101 });
        expect(list.items.map(row => row.id)).toEqual([1001]);
        await list.change({ tab: 'shared', search: '  còpia + 20% & _a  ', sortBy: 'name', sortOrder: 'asc' });
        const url = new URL(read.mock.calls[2][0], 'https://test.invalid');
        expect(url.pathname).toBe('/prompt-templates/shared');
        expect(Object.fromEntries(url.searchParams)).toEqual({
            limit: '10', offset: '0', page_info: 'true', search: 'còpia + 20% & _a',
            sort_by: 'name', sort_order: 'asc'
        });
        expect(list.error).toBeNull();
        expect(list.items[0].is_owner).toBe(false);
    });

    it.each(['resolve', 'reject'])('ignores a stale %s after changing tabs', async mode => {
        let finish!: () => void;
        read.mockImplementationOnce(url => new Promise((resolve, reject) => {
            finish = () => mode === 'resolve' ? resolve(page(url)) : reject(new Error('late'));
        })).mockImplementation(async url => page(url, 3));
        const list = new TemplatePager();
        const prior = list.refresh();
        await list.change({ tab: 'shared' });
        expect(read.mock.calls[0][1]?.signal?.aborted).toBe(true);
        finish();
        await prior;
        expect(list.loading).toBe(false);
        expect(list.error).toBeNull();
        expect(list.total).toBe(3);
        expect(list.items[0].is_owner).toBe(false);
    });

    it('debounces input, limits code points and drops work on close', async () => {
        vi.useFakeTimers();
        read.mockImplementation(async url => page(url));
        const list = new TemplatePager();
        list.change({ search: 'draft' }, true);
        list.change({ search: '📚'.repeat(256) }, true);
        await vi.advanceTimersByTimeAsync(250);
        expect(read).toHaveBeenCalledOnce();
        expect(list.items.length).toBe(10);
        await list.change({ search: 'a'.repeat(257) });
        expect(list.error).toBe('length');
        expect(list.items).toEqual([]);
        list.change({ search: 'closing' }, true);
        list.cancel();
        await vi.runAllTimersAsync();
        expect(read).toHaveBeenCalledOnce();
        expect(list.loading).toBe(false);
    });

    it('makes at most one corrective read when a last page disappears', async () => {
        read.mockImplementation(async url => page(url, 20));
        const list = new TemplatePager();
        await list.change({ page: 3 });
        expect(list.page).toBe(2);
        expect(list.items[0].id).toBe(11);
        expect(read).toHaveBeenCalledTimes(2);
        read.mockImplementationOnce(async url => page(url, 0));
        await list.refresh();
        expect(list.page).toBe(1);
        expect(list.items.length).toBe(0);
        expect(list.error).toBeNull();
        expect(read).toHaveBeenCalledTimes(3);
    });

    it.each(['network', 'truncated', 'missing', 'wrong tab', 'wrong page', 'wrong sort', 'wrong query', 'duplicate'])
        ('handles %s responses and allows a clean retry', async problem => {
            read.mockImplementationOnce(async url => {
                const result = page(url);
                if (problem === 'network') throw new Error('unavailable');
                if (problem === 'truncated') result.data.pop();
                if (problem === 'missing') return {};
                if (problem === 'wrong tab') result.data[0].is_owner = false;
                if (problem === 'wrong page') result.pagination.page += 1;
                if (problem === 'wrong sort') result.sort.field = 'name';
                if (problem === 'wrong query') result.filters_applied = { search: 'other' };
                if (problem === 'duplicate') result.data[0].id = result.data[1].id;
                return result;
            }).mockImplementation(async url => page(url, 1));
            const list = new TemplatePager();
            await list.refresh();
            expect(list.error).toBe('read');
            expect(list.loading).toBe(false);
            expect(list.items).toEqual([]);
            await list.refresh();
            expect(list.error).toBeNull();
            expect(list.total).toBe(1);
        });
});
