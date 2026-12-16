export type Edits = Record<string, string>;

function modelName(value: unknown): value is string {
    return typeof value === 'string' && /^\S+$/.test(value);
}

function positive(value: unknown): value is number {
    return typeof value === 'number' && Number.isInteger(value) && value > 0 && value <= 2147483647;
}

/** Preserve undiscovered models while an organization edits other settings. */
export function contextChoices(enabled: unknown, saved: unknown, fallback: unknown, edits: Edits) {
    // Older servers omit both fields. Never imply that they can save a context override.
    if (!positive(fallback) || !saved || typeof saved !== 'object' || Array.isArray(saved)) return null;
    const previous = Object.entries(saved);
    if (previous.some(([name, value]) => !modelName(name) || !positive(value))) return null;
    const active = new Set(Array.isArray(enabled) ? enabled.filter(modelName) : []);
    const values = new Map(previous.map(([name, n]) => [name, String(n)]));
    for (const [name, input] of Object.entries(edits)) values.set(name, input);
    const rows = [...new Set([...active, ...values.keys()])].map((name) => {
        const input = values.get(name) ?? '';
        const value = input.trim();
        const invalid = !!value && (!/^\d+$/.test(value) || !positive(Number(value)));
        return {name, active: active.has(name), input, value, invalid};
    });
    const invalid = rows.some(row => row.invalid);
    const changed = Object.keys(edits).length > 0;
    const windows = Object.fromEntries(rows.filter(row => row.value).map(row => [row.name, Number(row.value)]));
    return {rows, fallback, invalid, patch: changed && !invalid ? {ollama_context_windows: windows} : {}};
}

export type ChoiceList = NonNullable<ReturnType<typeof contextChoices>>;
