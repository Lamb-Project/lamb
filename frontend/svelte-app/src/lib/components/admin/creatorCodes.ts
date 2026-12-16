// Validate receipts before exposing a one-time code or changing the table.
export interface CreatorCode {
    id: number;
    hint: string;
    label: string;
    enabled: boolean;
    status: 'active' | 'disabled' | 'used_up' | 'expired';
    max_uses: number | null;
    expires_at: number | null;
    use_count: number;
}

export function codeRow(row: Partial<CreatorCode>): CreatorCode {
    const { id, hint, label, enabled, status, max_uses, expires_at, use_count } = row;
    if (typeof id !== 'number' || !Number.isSafeInteger(id) || id < 1 ||
        typeof hint !== 'string' || !/^[A-Z0-9]{4}$/.test(hint) ||
        typeof label !== 'string' || typeof enabled !== 'boolean' ||
        (status !== 'active' && status !== 'disabled' && status !== 'used_up' && status !== 'expired') ||
        enabled === (status === 'disabled') ||
        (max_uses !== null && (typeof max_uses !== 'number' || !Number.isSafeInteger(max_uses) || max_uses < 1)) ||
        (expires_at !== null && (typeof expires_at !== 'number' || !Number.isSafeInteger(expires_at) ||
            !Number.isFinite(new Date(expires_at * 1000).getTime()))) ||
        typeof use_count !== 'number' || !Number.isSafeInteger(use_count) || use_count < 0) {
        throw new Error('Invalid creator code row');
    }
    // Never keep a clear code in the list, even if the server returned one.
    return { id, hint, label, enabled, status, max_uses, expires_at, use_count };
}

export function codeList(value: unknown): CreatorCode[] {
    if (!Array.isArray(value)) throw new Error('Missing creator code list');
    const rows = value.map(codeRow);
    if (new Set(rows.map(row => row.id)).size !== rows.length) throw new Error('Repeated creator code');
    return rows;
}

export function newCode(data: Partial<CreatorCode> & { code?: string }, previous: CreatorCode[]) {
    const row = codeRow(data);
    const code = data.code;
    if (typeof code !== 'string' || !/^[A-Z0-9]{4}(-[A-Z0-9]{4}){2}$/.test(code) ||
        !code.endsWith(row.hint) || previous.some(item => item.id === row.id)) {
        throw new Error('Missing or inconsistent creator code');
    }
    return { row, code };
}

export function confirmedText(data: {page_text?: unknown, effective_page_text?: unknown}) {
    if (typeof data.page_text !== 'string' || typeof data.effective_page_text !== 'string') {
        throw new Error('Missing onboarding text');
    }
    return { own: data.page_text, effective: data.effective_page_text };
}
