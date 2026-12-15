<script lang="ts">
    import { onDestroy } from 'svelte';
    import { _, locale } from '$lib/i18n';
    import Pagination from '$lib/components/common/Pagination.svelte';
    import { TemplatePager, type PromptTemplate, type TemplateTab } from '$lib/stores/templatePager.svelte';
    import {
        templateSelectModalOpen, closeTemplateSelectModal, selectTemplateFromModal
    } from '$lib/stores/templateStore';

    let { onSelect }: { onSelect?: (template: PromptTemplate) => void } = $props();
    let pager = $state(new TemplatePager());
    let selected = $state<number | null>(null);
    const chosen = $derived(pager.items.find(item => item.id === selected));

    function showPicker(dialog: HTMLDialogElement) {
        const session = new TemplatePager();
        pager = session;
        selected = null;
        dialog.showModal();
        void session.refresh();
        return {
            destroy() {
                session.cancel();
                dialog.close();
            }
        };
    }

    onDestroy(() => {
        if ($templateSelectModalOpen) closeTemplateSelectModal();
    });

    function change(next: { tab?: TemplateTab; page?: number; limit?: number; search?: string }) {
        selected = null;
        void pager.change(next, next.search !== undefined);
    }

    function apply() {
        const item = chosen;
        if (!item || pager.loading || pager.error) return;
        selectTemplateFromModal(item);
        onSelect?.(item);
    }
</script>

{#if $templateSelectModalOpen}
    <dialog use:showPicker aria-labelledby="template-picker-title"
        class="m-auto w-11/12 max-w-4xl rounded-lg bg-white p-0 text-gray-900 shadow-xl backdrop:bg-black/50"
        oncancel={closeTemplateSelectModal}
        onpointerdown={event => { if (event.target === event.currentTarget) closeTemplateSelectModal(); }}>
        <div class="flex max-h-[85dvh] flex-col">
            <div class="space-y-3 border-b p-4">
                <div class="flex items-center justify-between gap-2">
                    <h2 class="text-lg font-semibold" id="template-picker-title">{$_('promptTemplates.selectTemplate')}</h2>
                    <button type="button" class="rounded p-2 text-sm hover:bg-gray-100"
                        onclick={closeTemplateSelectModal}>{$_('common.close')}</button>
                </div>
                <input type="search" class="w-full rounded border-gray-300 text-sm"
                    placeholder={$_('promptTemplates.search')} aria-label={$_('promptTemplates.searchPlaceholder')}
                    value={pager.search} oninput={event => change({ search: event.currentTarget.value })}
                    onkeydown={event => { if (event.key === 'Enter') event.preventDefault(); }} />
                <div class="flex flex-wrap gap-2">
                    <button type="button" aria-pressed={pager.tab === 'my'} onclick={() => change({ tab: 'my' })}
                        class="rounded px-3 py-2 text-sm aria-pressed:bg-brand aria-pressed:text-white">
                        {$_('promptTemplates.myTemplates')}
                    </button>
                    <button type="button" aria-pressed={pager.tab === 'shared'} onclick={() => change({ tab: 'shared' })}
                        class="rounded px-3 py-2 text-sm aria-pressed:bg-brand aria-pressed:text-white">
                        {$_('promptTemplates.sharedTemplates')}
                    </button>
                </div>
            </div>
            <div class="min-h-0 flex-1 space-y-2 overflow-y-auto p-4" aria-busy={pager.loading}>
                {#if pager.error}
                    <div class="py-4 text-center text-sm" role="alert">
                        {pager.error === 'length' ? $_('templatePages.length') : $_('templatePages.read')}
                        {#if pager.error === 'read'}
                            <button type="button" class="ml-2 underline" onclick={() => pager.refresh()}>{$_('common.retry')}</button>
                        {/if}
                    </div>
                {:else if pager.loading}
                    <p role="status">{$_('common.loading')}</p>
                {:else if !pager.items.length}
                    <p role="status">
                        {pager.search.trim() ? $_('promptTemplates.noResults')
                            : pager.tab === 'my' ? $_('promptTemplates.noTemplates') : $_('promptTemplates.noShared')}
                    </p>
                {:else}
                    {#each pager.items as item (item.id)}
                        <button type="button" data-template-id={item.id} aria-pressed={chosen?.id === item.id}
                            onclick={() => selected = item.id}
                            class="block w-full break-words rounded-lg border p-3 text-left hover:bg-gray-50 aria-pressed:border-brand aria-pressed:bg-blue-50">
                            <span class="block font-medium">{item.name}</span>
                            {#if item.description}<span class="block text-sm">{item.description}</span>{/if}
                            <span class="flex flex-wrap gap-3 text-xs text-gray-600">
                                {#if item.owner_name}<span>{$_('templateList.owner', { values: { name: item.owner_name } })}</span>{/if}
                                {#if item.is_shared}<span>{$_('templateList.shared')}</span>{/if}
                                <span>{$_('templateList.updated', { values: { date: new Date(item.updated_at * 1000).toLocaleDateString($locale || 'en') } })}</span>
                            </span>
                        </button>
                    {/each}
                    {#if pager.pages > 1}
                        <Pagination currentPage={pager.page} totalPages={pager.pages}
                            totalItems={pager.total} itemsPerPage={pager.limit}
                            on:pageChange={event => change({ page: event.detail.page })}
                            on:itemsPerPageChange={event => change({ limit: event.detail.itemsPerPage })} />
                    {/if}
                {/if}
            </div>
            <div class="flex flex-wrap justify-end gap-3 border-t p-4">
                <button type="button" class="rounded px-3 py-2 text-sm hover:bg-gray-100" onclick={closeTemplateSelectModal}>
                    {$_('common.cancel')}
                </button>
                <button type="button" class="rounded bg-brand px-3 py-2 text-sm text-white disabled:opacity-50"
                    disabled={!chosen || pager.loading || Boolean(pager.error)} onclick={apply}>
                    {$_('promptTemplates.applyTemplate')}
                </button>
            </div>
        </div>
    </dialog>
{/if}
