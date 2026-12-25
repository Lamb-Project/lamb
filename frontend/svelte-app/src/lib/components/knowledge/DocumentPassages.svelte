<!-- How a document was cut, to see what an assistant can find in it. -->
<script>
    import { onMount } from 'svelte';
    import { _ } from '$lib/i18n';
    import { getPassages } from '$lib/services/knowledgeDocuments';
    import PassageText from './PassageText.svelte';

    /** @type {{ kbId: string, itemId: string }} */
    let { kbId, itemId } = $props();
    /** @type {import('$lib/services/knowledgeDocuments').Passage[]} */
    let passages = $state([]);
    let total = $state(0);
    let loading = $state(false);
    let error = $state('');
    const life = new AbortController();

    async function more() {
        loading = true;
        error = '';
        try {
            const found = await getPassages(kbId, itemId, passages.length, life.signal);
            passages.push(...found.passages);
            total = found.total;
        } catch (problem) {
            if (!life.signal.aborted) error = problem instanceof Error ? problem.message : $_('knowledge.failed');
        } finally {
            loading = false;
        }
    }

    onMount(() => {
        void more();
        return () => life.abort();
    });
</script>

<section aria-label={$_('knowledge.passages')} class="bg-gray-50 p-4">
    {#if error}<p role="alert" class="text-sm text-red-700">{error}</p>{/if}
    <ol class="space-y-2">
        {#each passages as passage (passage.position)}
            <PassageText text={passage.text} first={passage.first_page} last={passage.last_page} />
        {/each}
    </ol>
    {#if loading}
        <p class="mt-2 text-sm text-gray-500">{$_('common.loading')}</p>
    {:else if error || passages.length < total}
        <button type="button" class="mt-3 text-sm text-brand underline" onclick={more}>
            {$_(error ? 'knowledgeBases.list.retry' : 'knowledge.more')}
        </button>
    {/if}
</section>
