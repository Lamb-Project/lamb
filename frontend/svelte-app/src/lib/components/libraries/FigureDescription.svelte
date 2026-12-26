<!-- One figure of a document and what an assistant reads in its place. -->
<script>
    import { onMount } from 'svelte';
    import { _ } from '$lib/i18n';
    import { figureImage } from '$lib/services/libraryDocument';

    /**
     * @type {{ organizationId: number, libraryId: string, itemId: string, figure: import('$lib/services/libraryService').Figure, text: string,
     *   step?: string, onsuggest?: () => void }}
     */
    // `step` is "", "asking", "suggested" or what went wrong.
    let { organizationId, libraryId, itemId, figure, text = $bindable(), step = '', onsuggest } = $props();
    let address = $state('');
    let missing = $state(false);
    const id = $props.id();

    onMount(() => {
        const life = new AbortController();
        figureImage(organizationId, libraryId, itemId, figure.name, life.signal)
            .then((image) => { if (!life.signal.aborted) address = URL.createObjectURL(image); })
            .catch(() => { missing = true; });
        return () => {
            life.abort();
            if (address) URL.revokeObjectURL(address);
        };
    });
</script>

<li class="flex flex-col gap-3 rounded border border-gray-200 bg-white p-3 sm:flex-row">
    <div class="flex h-36 w-full shrink-0 items-center justify-center bg-gray-100 sm:w-48">
        {#if address}
            <img src={address} alt={figure.description || figure.name} class="max-h-36 max-w-full object-contain" />
        {:else if missing}
            <span class="p-2 text-xs text-gray-600">{$_('documentCorrections.noImage')}</span>
        {/if}
    </div>
    <div class="min-w-0 flex-1">
        <label for={id} class="block text-xs text-gray-600">
            {figure.page ? $_('knowledge.page', { values: { page: figure.page } }) + ' · ' : ''}{figure.name}
        </label>
        <textarea {id} bind:value={text} rows="3" maxlength="1000" disabled={step === 'asking'}
            class="mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 text-sm"></textarea>
        {#if step === 'asking'}
            <p role="status" class="mt-1 text-xs text-gray-600">{$_('documentCorrections.asking')}</p>
        {:else if step === 'suggested' && text.trim() !== figure.original}
            <p role="status" class="mt-1 text-xs text-amber-800">{$_('documentCorrections.suggested')}</p>
        {:else if step && step !== 'suggested'}
            <p role="alert" class="mt-1 text-xs text-red-700">{$_(`figureDescriptions.problem.${step}`, { default: $_('figureDescriptions.problem.other') })}</p>
        {/if}
        {#if !text.trim()}<p class="mt-1 text-xs text-gray-600">{$_('documentCorrections.leftOut')}</p>{/if}
        {#if onsuggest}
            <button type="button" class="mt-1 mr-3 text-xs text-brand underline disabled:opacity-50" disabled={step === 'asking'} onclick={onsuggest}>
                {$_('documentCorrections.suggest')}
            </button>
        {/if}
        {#if text.trim() !== figure.original}
            <button type="button" class="mt-1 text-xs text-brand underline" onclick={() => { text = figure.original; }}>
                {$_('documentCorrections.original')}
            </button>
        {/if}
    </div>
</li>
