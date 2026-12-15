import type { Book } from './service';

export type Item = {
    id: string; type: string; enabled: boolean; target: string; run_on: string;
    options: {notepads?: Record<string, string>; [key: string]: unknown};
};
export type Mode = 'title' | 'number' | 'random';
export type Selection = { alias: string; book: Book; mode: Mode; from: number; to: number };

function item(type: string, all: Item[]): Item {
    let n = 1;
    while (all.some(value => value.id === type + n)) n++;
    return { type, id: type + n, enabled: true, options: {}, target: 'system_prompt', run_on: 'conversation_start' };
}

export function aliasFor(book: Book, items: Item[]) {
    const known = items.find(row => row.type === 'page')?.options?.notepads ?? {};
    const existing = Object.keys(known).find(key => known[key] === book.id);
    if (existing) return existing;
    const base = book.name.normalize('NFKD').replace(/\p{Mark}/gu, '').toLowerCase()
        .replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'book';
    let alias = base;
    let n = 2;
    while (Object.hasOwn(known, alias)) alias = base + '-' + n++;
    return alias;
}

export function addRandom(items: Item[]) {
    const next = [...items];
    const page = next.findIndex(entry => entry.type === 'page');
    next.splice(page < 0 ? next.length : page, 0, item('random', items));
    return next;
}

export function insert(items: Item[], value: Selection) {
    const {book,mode,from,to} = value;
    const alias = value.alias.trim();
    const current = items.find(entry => entry.type === 'page') ?? item('page',items);
    const bindings = current.options?.notepads ?? {};
    if (!/^[\w-]{1,64}$/.test(alias) || (Object.hasOwn(bindings,alias) && bindings[alias] !== book.id))
        return { error: 'notepadFilter.invalidAlias' } as const;
    if (!Number.isInteger(from) || from < 1 || from > book.pages.length ||
        (mode === 'random' && (!Number.isInteger(to) || to < from || to > book.pages.length)))
        return { error: 'notepadFilter.invalidRange' } as const;
    const selector = mode === 'random' ? '{{RANDOM:' + from + '-' + to + '}}'
        : mode === 'number' ? String(from) : book.pages[from - 1].title;
    const next = items.filter(entry => entry !== current);
    if (mode === 'random' && !next.some(entry => entry.type === 'random' && entry.enabled))
        next.push(item('random', items));
    const notepads = { ...bindings, [alias]: book.id };
    next.push({ ...current, enabled:true, options:{ notepads } });
    if (next.length > 20 || Object.keys(notepads).length > 20) return { error:'notepadFilter.full' } as const;
    return { items:next, marker:'{{PAGE:' + alias + ':' + selector + '}}' } as const;
}

export function unlink(items: Item[], index: number, alias: string) {
    const next = [...items];
    const current = items[index];
    const notepads = { ...current.options.notepads };
    delete notepads[alias];
    if (Object.keys(notepads).length) next[index] = { ...current, options:{ notepads } };
    else next.splice(index,1);
    return next;
}
