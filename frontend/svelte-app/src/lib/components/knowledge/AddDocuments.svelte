<!-- Choose documents of a Library. -->
<script>
    import { onMount } from 'svelte';
    import { resolve } from '$app/paths';
    import { _ } from '$lib/i18n';
    import { getItems, getLibraries } from '$lib/services/libraryService';
    import { addDocuments } from '$lib/services/knowledgeDocuments';

    /** @type {{ kbId: string, present: string[], added: () => void }} */
    let { kbId, present, added } = $props();
    let libraries = $state(/** @type {import('$lib/services/libraryService').Library[] | null} */ (null));
    let library = $state('');
    let items = $state(/** @type {import('$lib/services/libraryService').LibraryItem[] | null} */ (null));
    /** @type {string[]} */
    let chosen = $state([]);
    let adding = $state(false);
    let error = $state('');
    let request = 0;
    const available = $derived((items ?? []).filter((item) => item.status !== 'failed' && !present.includes(item.id)));

    /** @param {unknown} problem */
    const say = (problem) => { error = problem instanceof Error ? problem.message : $_('knowledge.failed'); };

    async function start() {
        error = '';
        try {
            libraries = await getLibraries();
        } catch (problem) {
            say(problem);
        }
    }

    async function open() {
        const mine = ++request;
        items = null;
        chosen = [];
        error = '';
        /** @type {import('$lib/services/libraryService').LibraryItem[]} */
        const found = [];
        try {
            for (let total = library ? 1 : 0; found.length < total;) {
                const page = await getItems(library, { limit: 100, offset: found.length });
                if (mine !== request) return;
                if (!page.items.length) break;
                found.push(...page.items);
                total = page.total;
            }
            items = library ? found : null;
        } catch (problem) {
            if (mine === request) say(problem);
        }
    }

    async function add() {
        adding = true;
        error = '';
        try {
            while (chosen.length) {
                await addDocuments(kbId, library, chosen.slice(0, 100));
                chosen = chosen.slice(100);
            }
        } catch (problem) {
            say(problem);
        } finally {
            adding = false;
            added();
        }
    }

    onMount(start);
</script>

<section aria-label={$_('knowledge.add')} class="rounded-lg bg-white p-6 shadow">
    <h3 class="text-base font-semibold text-gray-900">{$_('knowledge.add')}</h3>
    {#if error}
        <p role="alert" class="mt-2 text-sm text-red-700">
            {error}
            {#if !libraries || !items}
                <button type="button" class="ml-2 underline" onclick={libraries ? open : start}>{$_('knowledgeBases.list.retry')}</button>
            {/if}
        </p>
    {/if}
    {#if libraries?.length === 0}
        <p class="mt-2 text-sm text-gray-600">{$_('knowledge.noLibraries')}</p>
    {:else if libraries}
        <label for="knowledge-library" class="mt-3 block text-sm font-medium text-gray-700">{$_('knowledge.library')}</label>
        <select id="knowledge-library" bind:value={library} onchange={open} disabled={adding}
            class="mt-1 block w-full max-w-md rounded-md border border-gray-300 bg-white px-3 py-2 text-sm">
            <option value="">{$_('knowledge.chooseLibrary')}</option>
            {#each libraries as row (row.id)}<option value={row.id}>{row.name}</option>{/each}
        </select>
    {/if}
    {#if items && !available.length}
        <p class="mt-3 text-sm text-gray-600">{$_('knowledge.nothingToAdd')}</p>
    {:else if items}
        <fieldset class="mt-3" disabled={adding}>
            <legend class="text-sm font-medium text-gray-700">{$_('knowledge.documents')}</legend>
            <label class="mt-2 flex items-center gap-2 border-b border-gray-200 pb-2 text-sm">
                <input type="checkbox" checked={chosen.length === available.length}
                    onchange={(event) => { chosen = event.currentTarget.checked ? available.map((item) => item.id) : []; }} />
                {$_('knowledge.all')}
            </label>
            <div class="max-h-64 overflow-y-auto">
                {#each available as item (item.id)}
                    <label class="flex items-center gap-2 py-1 text-sm">
                        <input type="checkbox" bind:group={chosen} value={item.id} />
                        {item.title || item.original_filename}
                    </label>
                {/each}
            </div>
        </fieldset>
        <button type="button" onclick={add} disabled={!chosen.length || adding}
            class="mt-3 rounded-md bg-brand px-4 py-2 text-sm font-medium text-white hover:bg-brand-hover disabled:opacity-50">
            {$_(adding ? 'knowledge.adding' : 'knowledge.addButton')}
        </button>
    {/if}
    <p class="mt-3 text-sm text-gray-600">
        {$_('knowledge.importFirst')} <a class="text-brand underline" href={resolve('/libraries')}>{$_('knowledge.openLibraries')}</a>
    </p>
</section>
