<script>
    import { _ } from 'svelte-i18n';
    import { emptyBudget, updateBudget } from './contextBudget';
    /** @typedef {import('./contextBudget').Budget} Budget */
    /** @typedef {import('./contextBudget').Count} Count */
    /** @type {{target:import('./contextBudget').Destination, value:Budget|null,
     *   issue:string, change:(next:Budget|null)=>void}} */
    let {target, value, issue, change} = $props();
    let available = $derived(Boolean(target.endpoint_id && target.model));
    /** @type {{name:Count, label:string, min:number}[]} */
    const fields = [
        {name:'window', label:'contextWindow', min:32768},
        {name:'operating_limit', label:'contextLimit', min:1},
        {name:'output_reserve', label:'contextOutput', min:1},
        {name:'reasoning_reserve', label:'contextReasoning', min:0}
    ];
    /** @param {Count} key @param {HTMLInputElement} input */
    function edit(key, input) {
        if (value) change(updateBudget(value, key, Number.isNaN(input.valueAsNumber) ? null : input.valueAsNumber));
    }
</script>

<fieldset class="mt-4 rounded-lg border border-blue-200 bg-white p-4 min-w-0" data-context-settings>
    <legend class="px-1 font-semibold">{$_('aacSettings.contextTitle')}</legend>
    <label class="flex items-start gap-2">
        <input type="checkbox" class="mt-1" data-context-enabled checked={!!value} disabled={!available && !value}
            onchange={e => change(e.currentTarget.checked ? emptyBudget(target) : null)} />
        {$_('aacSettings.contextEnable')}
    </label>
    {#if !available}
        <p class="mt-2 text-sm">{$_('aacSettings.contextSelect')}</p>
    {/if}
    {#if value}
        <p class="mt-2 text-sm break-words" data-context-binding>{value.provider} / {value.model}</p>
        <p class="mt-1 mb-3 text-sm text-gray-700">{$_('aacSettings.contextHelp')}</p>
        <div class="grid gap-3 sm:grid-cols-2">
            {#each fields as field}
                <label class="text-sm min-w-0">{$_('aacSettings.' + field.label)}
                    <input type="number" step="1" min={field.min} max={Number.MAX_SAFE_INTEGER}
                        class="block w-full mt-1 rounded border p-2" required data-context-count={field.name}
                        disabled={issue === 'contextChanged'} value={value[field.name] ?? ''}
                        oninput={event => edit(field.name, event.currentTarget)} />
                </label>
            {/each}
        </div>
        {#if issue}
            <p class="mt-3 text-sm text-amber-900" role="alert" data-context-warning>{$_('aacSettings.' + issue)}</p>
            {#if issue === 'contextChanged' && available}
                <button class="mt-2 rounded border border-blue-700 px-3 py-1 text-blue-800"
                    type="button" data-context-recheck onclick={() => change(emptyBudget(target))}>
                    {$_('aacSettings.contextRecheck')}
                </button>
            {/if}
        {:else}
            <p class="mt-3 text-sm font-medium" data-context-left aria-live="polite">
                {$_('aacSettings.contextRoom', {values:{count:Number(value.operating_limit) - Number(value.output_reserve) - Number(value.reasoning_reserve)}})}
            </p>
        {/if}
    {/if}
</fieldset>
