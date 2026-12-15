<script lang="ts">
    import { tick } from 'svelte';
    import { _, locale } from '$lib/i18n';
    import { defaults, select, type Summary } from './usage';

    let { items, share, all = false, profile = false, profileOwner }: {
        items: Summary[];
        share?: (item: Summary) => void;
        all?: boolean;
        profile?: boolean;
        profileOwner?: string;
    } = $props();

    const size = 20;
    let filters = $state(defaults());
    let page = $state(1);
    let lang = $derived($locale || 'en');
    let calendar = $derived(new Intl.DateTimeFormat(lang, { dateStyle: 'medium', timeStyle: 'short' }));
    let numbers = $derived(new Intl.NumberFormat(lang));
    const source = $derived(profileOwner ? items.map(row => ({ ...row, owner: profileOwner })) : items);
    let filtered = $derived(select(source, filters, lang));
    let list: HTMLUListElement;
    let pages = $derived(Math.max(1, Math.ceil(filtered.length / size)));
    let current = $derived(Math.min(page, pages));
    let visible = $derived(filtered.slice((current - 1) * size, current * size));

    function total(n: number | null | undefined) {
        return n == null ? $_('assistantUsage.unavailable') : numbers.format(n);
    }
    function date(n: number | null | undefined) {
        if (n == null || !Number.isFinite(new Date(n * 1000).getTime())) return $_('assistantUsage.unavailable');
        return calendar.format(n * 1000);
    }
    async function move(to: number) {
        page = to;
        await tick();
        list?.focus({ preventScroll: true });
        list?.scrollIntoView({ block: 'start' });
    }
    function reset() {
        page = 1;
    }
</script>

<div class="min-w-0 space-y-4 text-sm" data-testid="assistant-usage">
    <p class="text-gray-600">{$_('assistantUsage.explanation')}</p>
    <div class="grid gap-3" style="grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr))"
        oninput={reset} onchange={reset}>
        <label class="col-span-full grid gap-1">
            {$_('assistantUsage.search')}
            <input type="search" bind:value={filters.query} />
        </label>
        <label class="grid min-w-0 gap-1">
            {$_('assistantUsage.status')}
            <select bind:value={filters.status}>
                <option value="any">{$_('assistantUsage.any')}</option>
                <option value="published">{$_('assistantUsage.published')}</option>
                <option value="draft">{$_('assistantUsage.draft')}</option>
            </select>
        </label>
        <label class="grid min-w-0 gap-1">
            {$_('assistantUsage.usage')}
            <select bind:value={filters.activity}>
                <option value="any">{$_('assistantUsage.any')}</option>
                <option value="used">{$_('assistantUsage.used')}</option>
                <option value="unused">{$_('assistantUsage.none')}</option>
                <option value="unknown">{$_('assistantUsage.unknown')}</option>
            </select>
        </label>
        <label class="grid min-w-0 gap-1">
            {$_('assistantUsage.sort')}
            <select bind:value={filters.sort}>
                <option value="created_at">{$_('assistantUsage.created')}</option>
                <option value="name">{$_('assistantUsage.name')}</option>
                {#if !profile}<option value="owner">{$_('assistantUsage.owner')}</option>{/if}
                <option value="chat_count">{$_('assistantUsage.chats')}</option>
                <option value="message_count">{$_('assistantUsage.messages')}</option>
                <option value="unique_users">{$_('assistantUsage.participants')}</option>
                <option value="last_activity">{$_('assistantUsage.last')}</option>
            </select>
        </label>
        <button type="button" class="self-end" onclick={() => { filters.descending = !filters.descending; reset(); }}>
            {filters.descending ? $_('assistantUsage.descending') : $_('assistantUsage.ascending')}
            <span aria-hidden="true">{filters.descending ? '↓' : '↑'}</span>
        </button>
    </div>
    <div class="flex flex-wrap items-center justify-between gap-2">
        <p role="status">{$_('assistantUsage.results')} <strong>{filtered.length} / {items.length}</strong></p>
        <button type="button" onclick={() => { filters = defaults(); reset(); }}>{$_('assistantUsage.clear')}</button>
    </div>
    <ul bind:this={list} tabindex="-1" class="scroll-mt-24 divide-y divide-gray-200">
        {#each visible as item (item.id)}
            <li class="space-y-3 py-4" data-assistant={item.id}>
                <div class="flex flex-wrap items-start justify-between gap-3">
                    <div class="min-w-0 flex-1">
                        <h3 class="font-semibold text-gray-900">{item.name}</h3>
                        {#if item.description}<p class="mt-1 text-gray-600">{item.description}</p>{/if}
                    </div>
                    <span class="rounded-full bg-slate-100 px-2 py-1 text-xs" class:text-green-800={item.published}>
                        {item.published ? $_('assistantUsage.published') : $_('assistantUsage.draft')}
                    </span>
                </div>
                <dl class="grid gap-3" style="grid-template-columns: repeat(auto-fit, minmax(min(100%, 9rem), 1fr))">
                    {#if all}<div><dt>{$_('assistantUsage.scope')}</dt><dd>{item.organization}</dd></div>{/if}
                    {#if !profile}<div><dt>{$_('assistantUsage.owner')}</dt><dd>{item.owner}</dd></div>{/if}
                    <div><dt>{$_('assistantUsage.chats')}</dt><dd>{total(item.chat_count)}</dd></div>
                    <div><dt>{$_('assistantUsage.messages')}</dt><dd>{total(item.message_count)}</dd></div>
                    <div><dt>{$_('assistantUsage.participants')}</dt><dd>{total(item.unique_users)}</dd></div>
                    <div><dt>{$_('assistantUsage.last')}</dt><dd>{item.chat_count === 0 ? $_('assistantUsage.none') : date(item.last_activity)}</dd></div>
                    <div><dt>{$_('assistantUsage.created')}</dt><dd>{date(item.created_at)}</dd></div>
                    {#if !profile}<div><dt>{$_('assistantUsage.recipients')}</dt><dd>{total(item.share_count)}</dd></div>{/if}
                </dl>
                {#if share && !all && !profile}
                    <button type="button" onclick={() => share?.(item)}>{$_('assistantUsage.manage')}</button>
                {/if}
            </li>
        {:else}
            <li class="py-6 text-center">{$_('assistantUsage.empty')}</li>
        {/each}
    </ul>
    {#if pages > 1}
        <div class="flex flex-wrap items-center justify-between gap-2">
            <button type="button" disabled={current === 1} onclick={() => move(current - 1)}>{$_('assistantUsage.previous')}</button>
            <span role="status">{$_('assistantUsage.page', { values: { page: current, total: pages } })}</span>
            <button type="button" disabled={current >= pages} onclick={() => move(current + 1)}>{$_('assistantUsage.next')}</button>
        </div>
    {/if}
</div>

<style>
    input, select, button { min-width: 0; border: 1px solid #94a3b8; border-radius: .375rem; padding: .5rem .75rem; background: white; }
    button:not(:disabled) { color: #15598c; font-weight: 500; }
    button:not(:disabled):hover { background: #eff6ff; }
    button:disabled { opacity: .5; }
    li { overflow-wrap: anywhere; }
    dt { color: #475569; font-size: .8125rem; }
    dd { font-weight: 500; font-variant-numeric: tabular-nums; }
</style>
