<!-- A Knowledge Base of the old KB Server: read it, ask it and delete its files. LAMB 1.2 removes this (#792). -->
<script>
    import { onMount } from 'svelte';
    import { workspace } from '$lib/session/team';
    import { _ } from '$lib/i18n';
    import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';
    import { deleteOldFile, getOldKnowledgeBase } from '$lib/services/knowledgeDocuments';
    import { knowledgeBaseFileUrl } from '$lib/services/knowledgeBaseFileUrl';
    import AskKnowledge from './AskKnowledge.svelte';
    import MoveFromOld from './MoveFromOld.svelte';

    /** @type {{ kbId: string, tab?: string }} */
    let { kbId, tab = 'files' } = $props();
    let base = $state(/** @type {import('$lib/services/knowledgeDocuments').OldKnowledgeBase | null} */ (null));
    let error = $state('');
    let busy = $state(false);
    let asking = $state(false);
    let target = $state(/** @type {import('$lib/services/knowledgeDocuments').OldFile | null} */ (null));
    const life = new AbortController();
    const mine = $derived(!workspace?.support && !!base?.is_owner);

    async function load() {
        try {
            base = await getOldKnowledgeBase(kbId, life.signal);
            error = '';
        } catch (problem) {
            if (!life.signal.aborted) error = problem instanceof Error ? problem.message : $_('knowledge.failed');
        }
    }

    async function remove() {
        busy = true;
        try {
            if (target) await deleteOldFile(kbId, target.id);
            await load();
        } catch (problem) {
            error = problem instanceof Error ? problem.message : $_('knowledge.failed');
        } finally {
            busy = false;
            asking = false;
            target = null;
        }
    }

    onMount(() => {
        void load();
        return () => life.abort();
    });
</script>

<p class="mb-4 rounded-md bg-amber-50 p-3 text-sm text-amber-900">{$_('knowledge.legacyHelp')}</p>
{#if error}
    <div role="alert" class="mb-4 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-700">
        {error}
        <button type="button" class="ml-2 underline" onclick={load}>{$_('knowledgeBases.list.retry')}</button>
    </div>
{/if}
{#if !base && !error}
    <p class="p-6 text-center text-gray-500">{$_('common.loading')}</p>
{:else if base}
    <span hidden data-aac-resource="kb" data-aac-id={kbId} data-aac-tab={tab}></span>
    <div class="space-y-6">
        <section aria-label={base.name} class="rounded-lg bg-white p-6 shadow">
            <h2 class="text-xl font-semibold text-gray-900">{base.name}</h2>
            {#if base.description}<p class="mt-1 text-sm text-gray-600">{base.description}</p>{/if}
            {#if base.shared_by}<p class="mt-1 text-xs text-gray-500">{$_('knowledgeBases.list.sharedBy', { values: { name: base.shared_by } })}</p>{/if}
        </section>

        <section aria-label={$_('knowledge.files')} class="overflow-hidden rounded-lg bg-white shadow">
            <h3 class="border-b border-gray-200 px-6 py-4 text-base font-semibold text-gray-900">
                {$_('knowledge.files')} <span class="text-sm font-normal text-gray-500">({base.files.length})</span>
            </h3>
            <ul class="divide-y divide-gray-200">
                {#each base.files as file (file.id)}
                    <li class="flex flex-wrap items-center gap-3 px-6 py-3">
                        <div class="min-w-0 flex-1 break-words text-sm">
                            {#if file.file_url}
                                <a href={knowledgeBaseFileUrl(file.file_url)} target="_blank" rel="noopener noreferrer" class="text-brand underline">{file.filename}</a>
                            {:else}{file.filename}{/if}
                            {#if file.citation}<p class="mt-1 text-xs text-gray-500">{file.citation}</p>{/if}
                        </div>
                        {#if mine}
                            <button type="button" class="text-sm text-red-700 underline" disabled={busy}
                                aria-label="{$_('knowledgeBases.delete')}: {file.filename}"
                                onclick={() => { target = file; asking = true; }}>{$_('knowledgeBases.delete')}</button>
                        {/if}
                    </li>
                {/each}
            </ul>
        </section>
        {#if mine && base.files.length}<MoveFromOld kind="kb" id={kbId} />{/if}
        <AskKnowledge {kbId} />
    </div>
{/if}

<ConfirmationModal bind:isOpen={asking} isLoading={busy} title={$_('knowledgeBases.delete')}
    message={$_('knowledge.confirmDeleteFile', { values: { title: target?.filename ?? '' } })} confirmText={$_('knowledgeBases.delete')}
    onconfirm={remove} oncancel={() => { asking = false; target = null; }} />
