<!-- What a teacher can correct in an imported document. The original file does not change. -->
<script>
    import { onMount } from 'svelte';
    import { _ } from '$lib/i18n';
    import { correctItem, getFigures } from '$lib/services/libraryService';
    import FigureDescription from './FigureDescription.svelte';

    const SHOWN = 10;
    /** @type {{ organizationId: number, libraryId: string, itemId: string, title: string, onsaved?: (title: string) => void }} */
    let { organizationId, libraryId, itemId, title, onsaved } = $props();
    // svelte-ignore state_referenced_locally
    let saved = $state(title);
    // svelte-ignore state_referenced_locally
    let name = $state(title);
    /** @type {import('$lib/services/libraryService').Figure[] | null} */
    let figures = $state(null);
    /** @type {Record<string, string>} */
    let texts = $state({});
    let shown = $state(SHOWN);
    let busy = $state(false);
    let failed = $state('');
    let done = $state(false);
    let alive = true;

    /** @param {import('$lib/services/libraryService').Figure[] | null} known */
    const edited = (known) => (known ?? []).filter((figure) => texts[figure.name].trim() !== figure.description);
    const changed = $derived(edited(figures));
    const renamed = $derived(name.trim() !== saved);

    async function load() {
        failed = '';
        try {
            const found = await getFigures(libraryId, itemId);
            if (!alive) return;
            texts = Object.fromEntries(found.map((figure) => [figure.name, figure.description]));
            figures = found;
        } catch {
            if (alive) failed = 'loadFailed';
        }
    }

    onMount(() => {
        void load();
        return () => { alive = false; };
    });

    /** @param {SubmitEvent} event */
    async function save(event) {
        event.preventDefault();
        busy = true;
        failed = '';
        done = false;
        try {
            const item = await correctItem(libraryId, itemId, {
                ...(renamed ? { title: name.trim() } : {}),
                ...(changed.length ? { figures: Object.fromEntries(changed.map((figure) => {
                    const text = texts[figure.name].trim();
                    return [figure.name, text === figure.original ? null : text];
                })) } : {})
            });
            if (!alive) return;
            saved = name = item.title;
            onsaved?.(item.title);
            await load();
            done = !failed;
        } catch {
            if (alive) failed = 'saveFailed';
        } finally {
            busy = false;
        }
    }
</script>

<form class="mt-6 border-t border-gray-200 pt-4" aria-label={$_('documentCorrections.heading')} onsubmit={save}>
    <h4 class="font-medium">{$_('documentCorrections.heading')}</h4>
    <label class="mt-2 block text-sm">
        {$_('documentCorrections.title')}
        <input type="text" bind:value={name} maxlength="500" required
            class="mt-1 block w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm" />
    </label>
    {#if figures?.length}
        <h5 class="mt-4 font-medium">{$_('documentCorrections.figures')} ({figures.length})</h5>
        <p class="mt-1 text-gray-600">{$_('documentCorrections.help')}</p>
        <ul class="mt-2 space-y-3">
            {#each figures.slice(0, shown) as figure (figure.name)}
                <FigureDescription {organizationId} {libraryId} {itemId} {figure} bind:text={texts[figure.name]} />
            {/each}
        </ul>
        {#if figures.length > shown}
            <button type="button" class="mt-2 text-brand underline" onclick={() => { shown += SHOWN; }}>{$_('documentCorrections.more')}</button>
        {/if}
    {/if}
    {#if failed}
        <p role="alert" class="mt-3 text-red-700">{$_(`documentCorrections.${failed}`)}
            {#if failed === 'loadFailed'}<button type="button" class="ml-2 underline" onclick={load}>{$_('libraryDocument.retry')}</button>{/if}
        </p>
    {/if}
    {#if done && !renamed && !changed.length}<p role="status" class="mt-3 text-green-800">{$_('documentCorrections.saved')}</p>{/if}
    <button type="submit" disabled={busy || !name.trim() || (!renamed && !changed.length)}
        class="mt-3 rounded-md bg-brand px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
        {$_(busy ? 'common.saving' : 'common.save')}
    </button>
</form>
