/** Metadata displayed by the admin views. Counts can be absent on an older server. */
export type Summary = {
    id: number;
    name: string;
    description?: string | null;
    owner?: string;
    organization?: string;
    published: boolean;
    created_at: number;
    chat_count?: number;
    message_count?: number | null;
    unique_users?: number;
    last_activity?: number | null;
    share_count?: number;
};

export type Filters = {
    query: string;
    status: 'any' | 'published' | 'draft';
    activity: 'any' | 'used' | 'unused' | 'unknown';
    sort: 'created_at' | 'name' | 'owner' | 'chat_count' | 'message_count' | 'unique_users' | 'last_activity';
    descending: boolean;
};

export function defaults(): Filters {
    return { query: '', status: 'any', activity: 'any', sort: 'created_at', descending: true };
}

export function endpoint(org: string | null, all: boolean) {
    return '/admin/org-admin/assistants' + (all ? '?all_organizations=true'
        : org ? '?org=' + encodeURIComponent(org) : '');
}

const count = (n: unknown) => typeof n === 'number' && Number.isSafeInteger(n) && n >= 0;

export function parseSummary(body: unknown, org: string | null, all: boolean): Summary[] {
    const rows = (body as { assistants?: Summary[] })?.assistants;
    if (!Array.isArray(rows)) throw new Error('Missing assistant list');
    const seen = new Set<number>();
    for (const row of rows) {
        if (!row || !count(row.id) || !row.id || seen.has(row.id)
            || typeof row.name !== 'string' || typeof row.owner !== 'string'
            || typeof row.published !== 'boolean' || !count(row.created_at)
            || (row.description != null && typeof row.description !== 'string')
            || (row.organization !== undefined && typeof row.organization !== 'string')
            || (all && !row.organization)
            || (!all && org && row.organization !== undefined && row.organization !== org)
            || [row.chat_count, row.unique_users, row.share_count].some(v => v !== undefined && !count(v))
            || [row.message_count, row.last_activity].some(v => v != null && !count(v))) {
            throw new Error('Unexpected assistant metadata');
        }
        seen.add(row.id);
    }
    return rows;
}

export function select(items: Summary[], filters: Filters, language: string) {
    const q = filters.query.trim().toLocaleLowerCase(language);
    const order = new Intl.Collator(language, { sensitivity: 'base', numeric: true });
    const filtered = items.filter(row => {
        if (filters.status !== 'any' && row.published !== (filters.status === 'published')) return false;
        if (filters.activity === 'used' && !(row.chat_count && row.chat_count > 0)) return false;
        if (filters.activity === 'unused' && row.chat_count !== 0) return false;
        if (filters.activity === 'unknown' && row.chat_count != null && row.message_count != null) return false;
        return !q || [row.name, row.owner, row.description, row.organization].some(
            value => value?.toLocaleLowerCase(language).includes(q)
        );
    });
    return filtered.sort((a, b) => {
        const x = a[filters.sort], y = b[filters.sort];
        // An unknown value belongs at the end in both directions.
        if (x == null || y == null) return x == null && y == null ? b.id - a.id : x == null ? 1 : -1;
        const delta = typeof x === 'number' && typeof y === 'number' ? x - y
            : order.compare(String(x), String(y));
        return (filters.descending ? -delta : delta) || b.id - a.id;
    });
}
