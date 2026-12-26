<!-- What a teacher can correct in an imported document. The original file does not change. -->
<script>
    import { onMount } from 'svelte';
    import { _ } from '$lib/i18n';
    import { correctItem, getFigures, getItem, requestSummary, suggestDescription } from '$lib/services/libraryService';
    import FigureDescription from './FigureDescription.svelte';

    const SHOWN = 10;
    const AT_ONCE = 3;
    /**
     * @type {{ organizationId: number, libraryId: string, itemId: string,
     *   item: import('$lib/services/libraryService').LibraryItem, onsaved?: (title: string) => void }}
     */
    let { organizationId, libraryId, itemId, item, onsaved } = $props();
    // svelte-ignore state_referenced_locally
    let current = $state(item);
    // svelte-ignore state_referenced_locally
    let name = $state(item.title);
    // svelte-ignore state_referenced_locally
    let words = $state(item.summary?.text ?? '');
    /** @type {import('$lib/services/libraryService').Figure[] | null} */
    let figures = $state(null);
    /** @type {Record<string, string>} */
    let texts = $state({});
    /** The model that can describe a figure. @type {{ provider: string, model: string, ready: boolean } | null} */
    let service = $state(null);
    /** What happens with each suggestion. @type {Record<string, string>} */
    let steps = $state({});
    let shown = $state(SHOWN);
    let busy = $state(false);
    let failed = $state('');
    let done = $state(false);
    let alive = true;

    /** @param {import('$lib/services/libraryService').Figure[] | null} known */
    const edited = (known) => (known ?? []).filter((figure) => texts[figure.name].trim() !== figure.description);
    const changed = $derived(edited(figures));
    const renamed = $derived(name.trim() !== current.title);
    const rewritten = $derived(words.trim() !== (current.summary?.text ?? ''));
    const unsaved = $derived(renamed || rewritten || changed.length > 0);
    const waiting = $derived(current.summary?.status === 'pending');
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let timer;

    async function load() {
        failed = '';
        try {
            const found = await getFigures(libraryId, itemId);
            if (!alive) return;
            texts = Object.fromEntries(found.figures.map((figure) => [figure.name, figure.description]));
            steps = {};
            service = found.service;
            figures = found.figures;
        } catch {
            if (alive) failed = 'loadFailed';
        }
    }

    /** The model needs some seconds. What the teacher writes meanwhile stays. */
    function follow() {
        clearTimeout(timer);
        if (!alive || current.summary?.status !== 'pending') return;
        timer = setTimeout(async () => {
            try {
                const found = await getItem(libraryId, itemId);
                if (!alive) return;
                const untouched = !rewritten;
                current = found;
                if (untouched) words = found.summary?.text ?? '';
            } catch {
                // Ask again.
            }
            follow();
        }, 3000);
    }

    onMount(() => {
        void load();
        follow();
        return () => { alive = false; clearTimeout(timer); };
    });

    async function summarize() {
        busy = true;
        failed = '';
        done = false;
        try {
            const found = await requestSummary(libraryId, itemId);
            if (!alive) return;
            current = { ...current, summary: found.summary };
            words = found.summary?.text ?? '';
            follow();
        } catch {
            if (alive) failed = 'summaryFailed';
        } finally {
            busy = false;
        }
    }

    // Those on the page that no teacher has described, so that each suggestion is seen before it is saved.
    /** @param {import('$lib/services/libraryService').Figure[] | null} known */
    const asImported = (known) => (known ?? []).slice(0, shown)
        .filter((figure) => !figure.corrected && !steps[figure.name] && texts[figure.name].trim() === figure.original);
    const undescribed = $derived(asImported(figures));
    const asking = $derived(Object.values(steps).includes('asking'));

    /** @param {import('$lib/services/libraryService').Figure[]} wanted */
    async function suggest(wanted) {
        const waiting = wanted.map((figure) => figure.name);
        done = false;
        for (const name of waiting) steps[name] = 'asking';
        await Promise.all(Array.from({ length: AT_ONCE }, async () => {
            for (let name = waiting.shift(); name && alive; name = waiting.shift()) {
                try {
                    texts[name] = await suggestDescription(libraryId, itemId, name);
                    steps[name] = 'suggested';
                } catch (/** @type {any} */ problem) {
                    const reason = problem?.response?.data?.detail;
                    steps[name] = typeof reason === 'string' && reason ? reason : 'other';
                }
            }
        }));
    }

    /** @param {SubmitEvent} event */
    async function save(event) {
        event.preventDefault();
        busy = true;
        failed = '';
        done = false;
        try {
            const found = await correctItem(libraryId, itemId, {
                ...(renamed ? { title: name.trim() } : {}),
                ...(rewritten ? { summary: words.trim() } : {}),
                ...(changed.length ? { figures: Object.fromEntries(changed.map((figure) => {
                    const text = texts[figure.name].trim();
                    return [figure.name, text === figure.original ? null : text];
                })) } : {})
            });
            if (!alive) return;
            current = { ...current, title: found.title, summary: found.summary };
            name = found.title;
            words = found.summary?.text ?? '';
            onsaved?.(found.title);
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
    <label class="mt-4 block text-sm">
        {$_('documentCorrections.summary')}
        <textarea bind:value={words} rows="4" maxlength="2000"
            class="mt-1 block w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm"></textarea>
    </label>
    <p class="mt-1 text-gray-600">{$_('documentCorrections.summaryHelp')}</p>
    {#if waiting}
        <p role="status" class="mt-1 text-gray-600">{$_('documentCorrections.summaryWaiting')}</p>
    {:else}
        {#if current.summary?.status === 'failed'}
            <p class="mt-1 text-red-700">{$_('documentCorrections.summaryProblem')}
                {$_(`documentCorrections.reason.${current.summary.problem}`, { default: $_('documentCorrections.reason.other') })}</p>
        {/if}
        {#if current.summary_service}
            <p class="mt-1">
                <button type="button" class="text-brand underline disabled:opacity-50" disabled={busy || !current.summary_service.ready} onclick={summarize}>
                    {$_(current.summary?.text ? 'documentCorrections.summarizeAgain' : 'documentCorrections.summarize')}
                </button>
                <span class="ml-1 text-xs text-gray-600">{current.summary_service.ready
                    ? $_('documentCorrections.sentTo', { values: { model: current.summary_service.model, provider: current.summary_service.provider } })
                    : $_('documentCorrections.reason.not_configured')}</span>
            </p>
        {/if}
    {/if}
    {#if figures?.length}
        <h5 class="mt-4 font-medium">{$_('documentCorrections.figures')} ({figures.length})</h5>
        <p class="mt-1 text-gray-600">{$_('documentCorrections.help')}</p>
        {#if service}
            <p class="mt-2">
                {#if service.ready && undescribed.length > 1}
                    <button type="button" class="text-brand underline disabled:opacity-50" disabled={busy || asking} onclick={() => suggest(undescribed)}>
                        {$_('documentCorrections.suggestAll', { values: { n: undescribed.length } })}
                    </button>
                {/if}
                <span class="text-xs text-gray-600">{service.ready
                    ? $_('documentCorrections.figureSentTo', { values: { model: service.model, provider: service.provider } })
                    : $_('figureDescriptions.problem.not_configured')}</span>
            </p>
        {/if}
        <ul class="mt-2 space-y-3">
            {#each figures.slice(0, shown) as figure (figure.name)}
                <FigureDescription {organizationId} {libraryId} {itemId} {figure} bind:text={texts[figure.name]}
                    step={steps[figure.name] ?? ''} onsuggest={service?.ready ? () => suggest([figure]) : undefined} />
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
    {#if done && !unsaved}<p role="status" class="mt-3 text-green-800">{$_('documentCorrections.saved')}</p>{/if}
    <button type="submit" disabled={busy || asking || !name.trim() || !unsaved}
        class="mt-3 rounded-md bg-brand px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
        {$_(busy ? 'common.saving' : 'common.save')}
    </button>
</form>
