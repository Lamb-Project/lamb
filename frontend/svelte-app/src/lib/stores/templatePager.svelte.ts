import { apiJson } from '$lib/services/apiClient';

export type TemplateTab = 'my' | 'shared';
export type TemplateSort = 'name' | 'created_at' | 'updated_at';
export type AssistantPrompt = {
    id: number;
    name: string;
    description: string | null;
    system_prompt: string | null;
    prompt_template: string | null;
};

export type PromptTemplate = AssistantPrompt & {
    owner_name: string | null;
    is_shared: boolean;
    is_owner: boolean;
    updated_at: number;
};

type Query = {
    tab: TemplateTab;
    search: string;
    sortBy: TemplateSort;
    sortOrder: 'desc' | 'asc';
    page: number;
    limit: number;
};

function isAssistant(row: AssistantPrompt) {
    return row && Number.isSafeInteger(row.id) && row.id > 0 && typeof row.name === 'string'
        && [row.description, row.system_prompt, row.prompt_template]
            .every(value => value === null || typeof value === 'string');
}

function isRow(row: PromptTemplate, tab: TemplateTab) {
    return isAssistant(row) && (row.owner_name === null || typeof row.owner_name === 'string')
        && typeof row.is_shared === 'boolean' && row.is_owner === (tab === 'my')
        && (tab === 'my' || row.is_shared) && Number.isFinite(row.updated_at);
}

type Source<T> = {
    path: (tab: TemplateTab) => string;
    valid: (row: T, tab: TemplateTab) => boolean;
};

async function requestPage<T extends AssistantPrompt>(query: Query, signal: AbortSignal, source: Source<T>) {
    const { tab, search, sortBy, sortOrder, page, limit } = query;
    const offset = (page - 1) * limit;
    const params = new URLSearchParams({
        page_info: 'true', limit: String(limit), offset: String(offset),
        sort_by: sortBy, sort_order: sortOrder
    });
    if (search) params.set('search', search);
    const result = await apiJson(`${source.path(tab)}?${params}`, { signal });
    const data = result?.data;
    const meta = result?.pagination;
    const total = meta?.total;
    // A legacy or mismatched response must not appear as an empty collection.
    if (result?.success !== true || !Array.isArray(data) || !Number.isSafeInteger(total) || total < 0
        || meta.page !== page || meta.limit !== limit || meta.offset !== offset
        || meta.total_pages !== Math.ceil(total / limit)
        || data.length !== Math.max(0, Math.min(limit, total - offset))
        || (result.filters_applied?.search ?? '') !== search
        || result.sort?.field !== sortBy || result.sort?.order !== sortOrder
        || !data.every(row => source.valid(row, tab)) || new Set(data.map(row => row.id)).size !== data.length) {
        throw new Error('Invalid template page');
    }
    return { items: data as T[], total: total as number };
}

/** A mounted list or picker owns its own query and cancellation state. */
class PromptPages<T extends AssistantPrompt> {
    private readonly source: Source<T>;

    constructor(source: Source<T>) {
        this.source = source;
    }

    tab = $state<TemplateTab>('my');
    search = $state('');
    sortBy = $state<TemplateSort>('updated_at');
    sortOrder = $state<'desc' | 'asc'>('desc');
    page = $state(1);
    limit = $state(10);
    total = $state(0);
    items = $state.raw<T[]>([]);
    loading = $state(false);
    error = $state<'read' | 'length' | null>(null);
    pages = $derived(Math.max(1, Math.ceil(this.total / this.limit)));

    private controller?: AbortController;
    private pending?: ReturnType<typeof setTimeout>;

    cancel() {
        clearTimeout(this.pending);
        this.controller?.abort();
        this.loading = false;
    }

    change(criteria: Partial<Query>, debounce = false) {
        this.cancel();
        Object.assign(this, { page: 1, ...criteria });
        this.items = [];
        this.total = 0;
        this.error = null;
        if (debounce) {
            this.loading = true;
            this.pending = setTimeout(() => void this.refresh(), 250);
            return;
        }
        return this.refresh();
    }

    async refresh() {
        this.cancel();
        const { signal } = this.controller = new AbortController();
        const query = {
            tab: this.tab, search: this.search.trim(), sortBy: this.sortBy,
            sortOrder: this.sortOrder, limit: this.limit, page: this.page
        };
        if (Array.from(query.search).length > 256) {
            this.error = 'length';
            this.items = [];
            this.total = 0;
            return;
        }
        this.error = null;
        this.loading = true;
        try {
            let result = await requestPage(query, signal, this.source);
            if (signal.aborted) return;
            // Another editor may have removed the last row on this page.
            const last = Math.max(1, Math.ceil(result.total / query.limit));
            if (query.page > last) {
                query.page = last;
                if (result.total) {
                    result = await requestPage(query, signal, this.source);
                    if (signal.aborted) return;
                    if (!result.items.length && result.total) throw new Error('Template page moved again');
                }
            }
            this.items = result.items;
            this.total = result.total;
            this.page = result.total ? query.page : 1;
        } catch {
            if (signal.aborted) return;
            this.error = 'read';
            this.items = [];
            this.total = 0;
        } finally {
            if (!signal.aborted) this.loading = false;
        }
    }
}

export class TemplatePager extends PromptPages<PromptTemplate> {
    constructor() {
        super({
            path: tab => tab === 'my' ? '/prompt-templates/list' : '/prompt-templates/shared',
            valid: isRow
        });
    }
}

export class AssistantPromptPager extends PromptPages<AssistantPrompt> {
    constructor() {
        super({ path: () => '/assistant/get_assistants', valid: isAssistant });
    }
}
