<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from '$lib/i18n';
    import { listBooks, type Limits, type Shelf, type Summary } from './service';

    let { select, create, disabled = false }: {
        select: (item: Summary, limits: Limits) => void;
        create?: (limits: Limits) => void;
        disabled?: boolean;
    } = $props();

    let data: Shelf | null = $state(null);
    let search = $state('');
    let query = $state('');
    let target = $state(1);
    let loading = $state(true);
    let failed = $state(false);
    let pending: AbortController | null = null;

    async function load(page: number, next: string) {
        pending?.abort();
        const controller = new AbortController();
        pending = controller;
        loading = true;
        failed = false;
        target = page;
        query = next;
        try {
            const result = await listBooks(next, page, controller.signal);
            if (!controller.signal.aborted) data = result;
        } catch {
            if (!controller.signal.aborted) failed = true;
        } finally {
            if (!controller.signal.aborted) loading = false;
        }
    }

    onMount(() => {
        void load(1, '');
        return () => pending?.abort();
    });
</script>

<section class="space-y-3" data-notepad-shelf aria-label={$_('notepads.title')}>
    <div class="flex flex-wrap gap-2">
        <input type="search" class="min-w-0 flex-1 border rounded p-2" bind:value={search}
            onkeydown={e => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); void load(1,search); } }}
            aria-label={$_('notepads.search')} maxlength="120" placeholder={$_('notepads.search')} disabled={disabled}/>
        <button type="button" class="border rounded px-3 py-2" onclick={() => load(1, search)} disabled={disabled}>{$_('notepads.find')}</button>
        {#if create && data}
            <button type="button" class="rounded bg-brand text-white px-4 py-2" disabled={loading || disabled}
                onclick={() => data && create?.(data.limits)} data-new-notepad>{$_('notepads.new')}</button>
        {/if}
    </div>
    {#if loading}
        <p role="status">{$_('notepads.busy')}</p>
    {:else if failed}
        <p role="alert" class="text-red-700">{$_('notepads.loadError')}</p>
        <button type="button" class="border rounded px-3 py-1" onclick={() => load(target,query)}>{$_('notepads.retry')}</button>
    {:else if data}
        <ul class="divide-y border rounded-lg bg-white overflow-hidden">
            {#each data.items as item (item.id)}
                <li>
                    <button class="w-full flex items-center justify-between text-left gap-4 hover:bg-blue-50 p-3"
                        data-notepad-id={item.id} type="button" onclick={() => data && select(item, data.limits)}
                        disabled={disabled || (!create && !item.page_count)}>
                        <span class="min-w-0 [overflow-wrap:anywhere]">
                            <strong class="block text-brand">{item.name}</strong>
                            <span class="text-sm text-gray-600">
                                {$_('notepads.pages',{values:{count:item.page_count}})} ·
                                {item.is_owner ? (item.is_shared ? $_('notepads.shared') : $_('notepads.private'))
                                    : $_('notepads.readOnly',{values:{owner:item.owner_name}})}
                            </span>
                        </span>
                        <span aria-hidden="true" class="text-brand text-xl">›</span>
                    </button>
                </li>
            {:else}
                <li class="p-4">{$_('notepads.empty')}</li>
            {/each}
        </ul>
        {#if data.total > data.per_page}
            <div class="flex flex-wrap items-center justify-between gap-2 text-sm">
                <button type="button" disabled={disabled || data.page === 1} class="border rounded px-2 py-1 disabled:opacity-50"
                    onclick={() => data && load(data.page - 1,query)}>{$_('notepads.previous')}</button>
                <span>{$_('notepads.range',{values:{start:(data.page - 1)*data.per_page + 1,
                    end:Math.min(data.total,data.page*data.per_page),total:data.total}})}</span>
                <button type="button" disabled={disabled || data.page * data.per_page >= data.total}
                    class="border rounded px-2 py-1 disabled:opacity-50" onclick={() => data && load(data.page + 1,query)}>{$_('notepads.next')}</button>
            </div>
        {/if}
    {/if}
</section>
