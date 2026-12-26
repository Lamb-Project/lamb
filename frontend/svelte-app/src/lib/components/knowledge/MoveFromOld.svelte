<!-- Copy the material of the old KB Server to a new Knowledge Base, and change the assistant to it. LAMB 1.2 removes this (#665). -->
<script>
    import { onMount } from 'svelte';
    import { resolve } from '$app/paths';
    import { _ } from '$lib/i18n';
    import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';
    import { getMove, prepareMove, switchAssistant, switchBack } from '$lib/services/legacyMove';

    /** @type {{ kind: 'assistant' | 'kb', id: string | number, onchanged?: () => void }} */
    let { kind, id, onchanged = () => {} } = $props();
    let move = $state(/** @type {import('$lib/services/legacyMove').MoveState | null} */ (null));
    let error = $state('');
    let busy = $state(false);
    let copying = $state(false);
    let asking = $state(false);
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let timer;
    const life = new AbortController();
    const sources = $derived(move?.sources ?? []);
    const waiting = $derived(sources.some((source) => source.waiting));
    const failed = $derived(sources.some((source) => source.failed));
    const started = $derived(sources.some((source) => source.new_kb_id));
    const ours = $derived(sources.some((source) => source.files));

    /** @param {() => Promise<import('$lib/services/legacyMove').MoveState>} action */
    async function run(action) {
        clearTimeout(timer);
        busy = true;
        try {
            move = await action();
            error = '';
            return true;
        } catch (problem) {
            if (!life.signal.aborted) error = problem instanceof Error ? problem.message : $_('knowledge.failed');
            return false;
        } finally {
            busy = false;
            if (!life.signal.aborted && !error && started && waiting) timer = setTimeout(load, 3000);
        }
    }

    const load = () => run(() => getMove(kind, id, life.signal));

    const prepare = async () => {
        copying = true;
        await run(copy);
        copying = false;
    };

    async function copy() {
        let found = await prepareMove(kind, id, life.signal);
        while (found.to_copy) {
            move = found;
            found = await prepareMove(kind, id, life.signal);
        }
        return found;
    }

    async function change() {
        const going = !move?.legacy;
        if (await run(() => (going ? switchBack(id) : switchAssistant(id, !!move?.missing)))) onchanged();
        asking = false;
    }

    /** @param {import('$lib/services/legacyMove').MovedFile} file */
    const explain = (file) => $_(`knowledge.problem.${file.problem}`, { default: file.problem ?? '' });

    onMount(() => {
        void load();
        return () => {
            clearTimeout(timer);
            life.abort();
        };
    });
</script>

{#if error}
    <div role="alert" class="m-4 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-700">
        {error}
        <button type="button" class="ml-2 underline" onclick={load}>{$_('knowledgeBases.list.retry')}</button>
    </div>
{/if}
{#if move?.legacy}
    <section aria-label={$_('knowledge.move.title')} class="m-4 rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-gray-800">
        <h3 class="font-semibold">{$_('knowledge.move.title')}</h3>
        <p class="mt-1">{$_(kind === 'kb' ? 'knowledge.move.kbHelp' : 'knowledge.move.help')}</p>
        {#each sources as source (source.id)}
            <div class="mt-3">
                <p class="font-medium">
                    {source.name}
                    {#if source.new_kb_id}
                        <a class="ml-2 font-normal text-brand underline" href={`${resolve('/knowledgebases')}?view=detail&id=${source.new_kb_id}`}>{$_('knowledge.move.open')}</a>
                    {/if}
                </p>
                {#if source.problem}
                    <p>{$_(`knowledge.move.problem.${source.problem}`, { values: { name: source.owner_name ?? '' } })}</p>
                {/if}
                {#if source.owner_name && source.new_kb_id && source.failed}
                    <p class="text-red-800">{$_('knowledge.move.theirFailed', { values: { count: source.failed, name: source.owner_name } })}</p>
                {/if}
                {#if started && source.files}
                    <ul class="mt-1 max-h-64 space-y-1 overflow-y-auto">
                        {#each source.files as file (file.id)}
                            <li>
                                {file.filename}: {$_(file.status === 'waiting' ? 'knowledge.status.pending' : file.status === 'left_out' ? 'knowledge.move.leftOut' : `knowledge.status.${file.status}`)}
                                {#if file.problem}<span class="text-red-800">{explain(file)}</span>{/if}
                                {#each file.note ?? [] as note (note)}<span class="block text-xs text-gray-600">{$_(`knowledge.move.note.${note}`)}</span>{/each}
                            </li>
                        {/each}
                    </ul>
                {/if}
            </div>
        {/each}
        <div class="mt-4 flex flex-wrap items-center gap-3">
            {#if ours && (!started || move.to_copy || failed)}
                <button type="button" onclick={prepare} disabled={busy} class="rounded-md bg-brand px-4 py-2 font-medium text-white hover:bg-brand-hover disabled:opacity-50">
                    {$_(copying ? 'knowledge.move.copying' : started ? 'knowledge.move.again' : 'knowledge.move.prepare')}
                </button>
            {/if}
            {#if move.can_switch}
                <button type="button" onclick={() => { asking = true; }} disabled={busy} class="rounded-md bg-brand px-4 py-2 font-medium text-white hover:bg-brand-hover disabled:opacity-50">{$_('knowledge.move.switch')}</button>
            {/if}
            {#if started && waiting}<span role="status">{$_('knowledge.move.waiting')}</span>{/if}
        </div>
    </section>
{:else if move?.can_go_back}
    <p class="m-4 text-sm text-gray-700">
        {$_('knowledge.move.moved')}
        <button type="button" class="ml-2 text-brand underline" disabled={busy} onclick={() => { asking = true; }}>{$_('knowledge.move.back')}</button>
    </p>
{/if}

<ConfirmationModal bind:isOpen={asking} isLoading={busy} variant="warning"
    title={$_(move?.legacy ? 'knowledge.move.switch' : 'knowledge.move.back')}
    message={$_(!move?.legacy ? 'knowledge.move.confirmBack' : move.missing ? 'knowledge.move.confirmMissing' : 'knowledge.move.confirmSwitch')}
    confirmText={$_(move?.legacy ? 'knowledge.move.switch' : 'knowledge.move.back')}
    onconfirm={change} oncancel={() => { asking = false; }} />
