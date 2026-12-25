<script>
    import { _ } from '$lib/i18n';
    import { ask } from '$lib/services/knowledgeDocuments';
    import PassageText from './PassageText.svelte';

    /** @type {{ kbId: string }} */
    let { kbId } = $props();
    let question = $state('');
    let found = $state(/** @type {import('$lib/services/knowledgeDocuments').Found[] | null} */ (null));
    let asking = $state(false);
    let error = $state('');

    /** @param {SubmitEvent} event */
    async function submit(event) {
        event.preventDefault();
        asking = true;
        error = '';
        found = null;
        try {
            found = await ask(kbId, question);
        } catch (problem) {
            error = problem instanceof Error ? problem.message : $_('knowledge.failed');
        } finally {
            asking = false;
        }
    }
</script>

<section aria-label={$_('knowledge.try')} class="rounded-lg bg-white p-6 shadow">
    <h3 class="text-base font-semibold text-gray-900">{$_('knowledge.try')}</h3>
    <p class="mt-1 text-sm text-gray-600">{$_('knowledge.tryHelp')}</p>
    <form class="mt-3 flex gap-2" onsubmit={submit}>
        <input type="text" bind:value={question} aria-label={$_('knowledge.question')} placeholder={$_('knowledge.question')}
            required class="min-w-0 flex-1 rounded-md border border-gray-300 px-3 py-2 text-sm" />
        <button type="submit" disabled={asking || !question.trim()}
            class="rounded-md bg-brand px-4 py-2 text-sm font-medium text-white hover:bg-brand-hover disabled:opacity-50">
            {$_(asking ? 'knowledge.searching' : 'knowledge.search')}
        </button>
    </form>
    {#if error}
        <p role="alert" class="mt-3 text-sm text-red-700">{error}</p>
    {:else if found?.length === 0}
        <p role="status" class="mt-3 text-sm text-gray-600">{$_('knowledge.nothingFound')}</p>
    {:else if found}
        <ol class="mt-3 space-y-2">
            {#each found as hit, index (index)}
                <PassageText title={hit.metadata.title ?? hit.metadata.filename ?? ''} text={hit.data} first={hit.metadata.first_page} last={hit.metadata.last_page} />
            {/each}
        </ol>
    {/if}
</section>
