<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from '$lib/i18n';
    import Pagination from '$lib/components/common/Pagination.svelte';
    import { AssistantPromptPager, type AssistantPrompt } from '$lib/stores/templatePager.svelte';

    let { onpick, oncancel }: { onpick: (assistant: AssistantPrompt) => void; oncancel: () => void } = $props();
    let dialog: HTMLDialogElement;
    const pager = new AssistantPromptPager();
    let selected = $state<AssistantPrompt | null>(null);

    onMount(() => {
        const node = dialog;
        node.showModal();
        void pager.refresh();
        return () => {
            pager.cancel();
            node.close();
        };
    });
</script>

<dialog bind:this={dialog} aria-labelledby="assistant-prompt-title" class="m-auto w-11/12 max-w-3xl rounded-lg bg-white p-0 text-gray-900 shadow-xl backdrop:bg-black/50"
    {oncancel} onpointerdown={event => { if (event.target === event.currentTarget) oncancel(); }}>
    <div class="flex max-h-[85dvh] flex-col">
        <header class="flex items-center justify-between gap-2 border-b p-4">
            <h2 class="text-lg font-semibold" id="assistant-prompt-title">{$_('promptTemplates.selectAssistant')}</h2>
            <button type="button" class="rounded p-2 text-sm hover:bg-gray-100" onclick={oncancel}>{$_('common.close')}</button>
        </header>
        {#if selected}
            {@const assistant = selected}
            <div class="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
                <h3 class="font-semibold">{assistant.name}</h3>
                <p class="text-sm">{$_('assistantPromptImport.replace')}</p>
                <h4 class="text-sm font-medium">{$_('promptTemplates.systemPrompt')}</h4>
                <pre class="whitespace-pre-wrap break-words rounded bg-gray-50 p-3 text-sm">{assistant.system_prompt || $_('assistantPromptImport.empty')}</pre>
                <h4 class="text-sm font-medium">{$_('promptTemplates.promptTemplate')}</h4>
                <pre class="whitespace-pre-wrap break-words rounded bg-gray-50 p-3 text-sm">{assistant.prompt_template || $_('assistantPromptImport.empty')}</pre>
            </div>
            <footer class="flex flex-wrap justify-end gap-3 border-t p-4">
                <button type="button" class="rounded px-3 py-2 text-sm" onclick={() => selected = null}>{$_('common.back')}</button>
                <button type="button" class="rounded bg-brand px-3 py-2 text-sm text-white" onclick={() => onpick(assistant)}>
                    {$_('assistantPromptImport.apply')}
                </button>
            </footer>
        {:else}
            <div class="p-4">
                <input type="search" class="w-full rounded border-gray-300 text-sm"
                    placeholder={$_('assistants.searchPlaceholder')} aria-label={$_('assistants.searchPlaceholder')}
                    value={pager.search} oninput={event => pager.change({ search: event.currentTarget.value }, true)} />
            </div>
            <div class="min-h-0 flex-1 space-y-2 overflow-y-auto px-4 pb-4" aria-busy={pager.loading}>
                {#if pager.error}
                    <p class="py-4 text-center text-sm" role="alert">
                        {pager.error === 'length' ? $_('templatePages.length') : $_('templatePages.import')}
                        {#if pager.error === 'read'}
                            <button type="button" class="ml-2 underline" onclick={() => pager.refresh()}>{$_('common.retry')}</button>
                        {/if}
                    </p>
                {:else if pager.loading}
                    <p role="status">{$_('common.loading')}</p>
                {:else if !pager.items.length}
                    <p role="status">{$_('templateList.noAssistants')}</p>
                {:else}
                    {#each pager.items as assistant (assistant.id)}
                        <button type="button" onclick={() => selected = assistant}
                            class="block w-full break-words rounded-lg border p-3 text-left hover:bg-gray-50">
                            <span class="block font-medium">{assistant.name}</span>
                            {#if assistant.description}<span class="block text-sm">{assistant.description}</span>{/if}
                        </button>
                    {/each}
                    {#if pager.pages > 1}
                        <Pagination currentPage={pager.page} totalPages={pager.pages}
                            totalItems={pager.total} itemsPerPage={pager.limit}
                            on:pageChange={event => pager.change({ page: event.detail.page })}
                            on:itemsPerPageChange={event => pager.change({ limit: event.detail.itemsPerPage })} />
                    {/if}
                {/if}
            </div>
            <footer class="flex justify-end border-t p-4">
                <button type="button" class="rounded px-3 py-2 text-sm" onclick={oncancel}>{$_('common.cancel')}</button>
            </footer>
        {/if}
    </div>
</dialog>
