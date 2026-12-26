<!-- A Knowledge Base inside LAMB. OldKnowledgeBase shows those of the old KB Server. -->
<script>
    import { onMount } from 'svelte';
    import { workspace } from '$lib/session/team';
    import { _ } from '$lib/i18n';
    import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';
    import { addDocuments, cancelRebuild, describe, getKnowledgeBase, rebuild, removeDocument } from '$lib/services/knowledgeDocuments';
    import AddDocuments from './AddDocuments.svelte';
    import AskKnowledge from './AskKnowledge.svelte';
    import DocumentPassages from './DocumentPassages.svelte';

    /** @type {{ kbId: string, tab?: string }} */
    let { kbId, tab = 'files' } = $props();
    let base = $state(/** @type {import('$lib/services/knowledgeDocuments').KnowledgeBase | null} */ (null));
    let error = $state('');
    let busy = $state(false);
    let editing = $state(false);
    let name = $state('');
    let description = $state('');
    let expanded = $state('');
    let removing = $state(/** @type {import('$lib/services/knowledgeDocuments').KnowledgeDocument | null} */ (null));
    let askingRemoval = $state(false);
    let askingRebuild = $state(false);
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let timer;
    const life = new AbortController();

    const mine = $derived(!workspace?.support && !!base?.can_modify);
    const waiting = ['importing', 'pending', 'processing'];
    /** @param {{ documents: { status: string }[] } | null | undefined} build */
    const unfinished = (build) => (build?.documents ?? []).filter((row) => waiting.includes(row.status)).length;
    const updating = $derived((base?.documents ?? []).some((row) => row.update === 'running'));
    const rebuildFailed = $derived((base?.rebuild?.documents ?? []).filter((row) => row.status === 'failed'));

    const colours = /** @type {Record<string, string>} */ ({
        ready: 'bg-green-100 text-green-800', failed: 'bg-red-100 text-red-800', withdrawn: 'bg-red-100 text-red-800'
    });

    async function load() {
        clearTimeout(timer);
        try {
            const found = await getKnowledgeBase(kbId, life.signal);
            base = found;
            error = '';
            if (unfinished(found) || unfinished(found.rebuild) || updating) timer = setTimeout(load, 3000);
        } catch (problem) {
            if (life.signal.aborted) return;
            error = problem instanceof Error ? problem.message : $_('knowledge.failed');
        }
    }

    /** @param {() => Promise<unknown>} action */
    async function run(action) {
        busy = true;
        try {
            await action();
            await load();
            return true;
        } catch (problem) {
            error = problem instanceof Error ? problem.message : $_('knowledge.failed');
            return false;
        } finally {
            busy = false;
        }
    }

    function edit() {
        name = base?.name ?? '';
        description = base?.description ?? '';
        editing = true;
    }

    /** @param {SubmitEvent} event */
    async function save(event) {
        event.preventDefault();
        if (await run(() => describe(kbId, { name, description }))) editing = false;
    }

    async function remove() {
        const target = removing;
        if (target) await run(() => removeDocument(kbId, target.item_id));
        askingRemoval = false;
        removing = null;
    }

    async function startRebuild() {
        await run(() => rebuild(kbId));
        askingRebuild = false;
    }

    /** @param {string | null} problem */
    const explain = (problem) => $_(`knowledge.problem.${problem}`, { default: $_('knowledge.problem.other') });

    onMount(() => {
        void load();
        return () => {
            clearTimeout(timer);
            life.abort();
        };
    });
</script>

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
            {#if editing}
                <form class="space-y-3" onsubmit={save}>
                    <label class="block text-sm font-medium text-gray-700">{$_('knowledgeBases.name')}
                        <input type="text" bind:value={name} required maxlength="200" class="mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 text-sm" />
                    </label>
                    <label class="block text-sm font-medium text-gray-700">{$_('knowledgeBases.description')}
                        <textarea bind:value={description} rows="2" class="mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 text-sm"></textarea>
                    </label>
                    <button type="submit" disabled={busy || !name.trim()} class="rounded-md bg-brand px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{$_('common.save')}</button>
                    <button type="button" class="ml-2 text-sm text-gray-700 underline" onclick={() => { editing = false; }}>{$_('common.cancel')}</button>
                </form>
            {:else}
                <div class="flex items-start justify-between gap-4">
                    <div>
                        <h2 class="text-xl font-semibold text-gray-900">{base.name}</h2>
                        {#if base.description}<p class="mt-1 text-sm text-gray-600">{base.description}</p>{/if}
                        {#if base.shared_by}<p class="mt-1 text-xs text-gray-500">{$_('knowledgeBases.list.sharedBy', { values: { name: base.shared_by } })}</p>{/if}
                    </div>
                    {#if mine}<button type="button" class="text-sm text-brand underline" onclick={edit}>{$_('knowledgeBases.edit')}</button>{/if}
                </div>
            {/if}
        </section>

        {#if base.rebuild}
            <section role="status" class="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
                <p>{$_('knowledge.rebuilding', { values: { left: unfinished(base.rebuild), total: base.rebuild.documents.length } })}</p>
                {#each rebuildFailed as row (row.item_id)}
                    <p class="mt-1">{row.title}: {explain(row.problem)}
                        {#if mine}<button type="button" class="ml-2 underline" disabled={busy}
                            onclick={() => run(() => addDocuments(kbId, row.library_id, [row.item_id]))}>{$_('knowledgeBases.list.retry')}</button>{/if}
                    </p>
                {/each}
                {#if mine}<button type="button" class="mt-2 underline" disabled={busy} onclick={() => run(() => cancelRebuild(kbId))}>{$_('knowledge.cancelRebuild')}</button>{/if}
            </section>
        {/if}

        <section aria-label={$_('knowledge.documents')} class="overflow-hidden rounded-lg bg-white shadow">
            <h3 class="border-b border-gray-200 px-6 py-4 text-base font-semibold text-gray-900">
                {$_('knowledge.documents')} <span class="text-sm font-normal text-gray-500">({base.documents.length})</span>
            </h3>
            {#if !base.documents.length}
                <p class="p-6 text-center text-gray-500">{$_('knowledge.empty')}</p>
            {/if}
            <ul class="divide-y divide-gray-200">
                {#each base.documents as row (row.item_id)}
                    <li>
                        <div class="flex flex-wrap items-center gap-3 px-6 py-3">
                            <div class="min-w-0 flex-1">
                                <p class="break-words text-sm font-medium text-gray-900">{row.title}</p>
                                {#if row.problem && row.status !== 'ready'}<p class="mt-1 text-xs text-red-700">{explain(row.problem)}</p>{/if}
                                {#if row.update === 'running'}
                                    <p class="mt-1 text-xs text-gray-600">{$_('knowledge.updating')}</p>
                                {:else if row.update === 'failed'}
                                    <p class="mt-1 text-xs text-red-700">{$_('knowledge.updateFailed')} {explain(row.problem)}
                                        {#if mine}<button type="button" class="ml-1 underline" disabled={busy}
                                            onclick={() => run(() => addDocuments(kbId, row.library_id, [row.item_id]))}>{$_('knowledgeBases.list.retry')}</button>{/if}
                                    </p>
                                {/if}
                            </div>
                            <span class="rounded-full px-2 py-0.5 text-xs font-medium {colours[row.status] ?? 'bg-yellow-100 text-yellow-800'}">{$_(`knowledge.status.${row.status}`)}</span>
                            {#if mine}
                                {#if row.status === 'ready'}
                                    <button type="button" class="text-sm text-brand underline" aria-expanded={expanded === row.item_id}
                                        onclick={() => { expanded = expanded === row.item_id ? '' : row.item_id; }}>
                                        {$_('knowledge.passagesOf', { values: { count: row.passage_count } })}
                                    </button>
                                {:else if row.status === 'failed'}
                                    <button type="button" class="text-sm text-brand underline" disabled={busy}
                                        onclick={() => run(() => addDocuments(kbId, row.library_id, [row.item_id]))}>{$_('knowledgeBases.list.retry')}</button>
                                {/if}
                                <button type="button" class="text-sm text-red-700 underline" disabled={busy}
                                    aria-label="{$_('knowledge.remove')}: {row.title}" onclick={() => { removing = row; askingRemoval = true; }}>{$_('knowledge.remove')}</button>
                            {/if}
                        </div>
                        {#if mine && expanded === row.item_id && row.status === 'ready'}<DocumentPassages {kbId} itemId={row.item_id} />{/if}
                    </li>
                {/each}
            </ul>
        </section>

        {#if mine}<AddDocuments {kbId} present={base.documents.map((row) => row.item_id)} added={load} />{/if}
        <AskKnowledge {kbId} />

        <section aria-label={$_('knowledge.settings')} class="rounded-lg bg-white p-6 text-sm text-gray-700 shadow">
            <h3 class="text-base font-semibold text-gray-900">{$_('knowledge.settings')}</h3>
            <p class="mt-2">{$_('knowledge.model')}: {base.settings.embedding.model} ({base.settings.embedding.provider})</p>
            {#if mine && !base.rebuild && base.documents.length}
                <p class="mt-2">{$_('knowledge.rebuildHelp')}</p>
                <button type="button" class="mt-2 text-brand underline" disabled={busy} onclick={() => { askingRebuild = true; }}>{$_('knowledge.rebuild')}</button>
            {/if}
        </section>
    </div>
{/if}

<ConfirmationModal bind:isOpen={askingRemoval} isLoading={busy} title={$_('knowledge.remove')}
    message={$_('knowledge.confirmRemove', { values: { title: removing?.title ?? '' } })} confirmText={$_('knowledge.remove')}
    onconfirm={remove} oncancel={() => { askingRemoval = false; removing = null; }} />
<ConfirmationModal bind:isOpen={askingRebuild} isLoading={busy} variant="info" title={$_('knowledge.rebuild')}
    message={$_('knowledge.confirmRebuild')} confirmText={$_('knowledge.rebuild')}
    onconfirm={startRebuild} oncancel={() => { askingRebuild = false; }} />
