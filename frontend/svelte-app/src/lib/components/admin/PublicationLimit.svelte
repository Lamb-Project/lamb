<script>
    import { _ } from '$lib/i18n';
    /** @type {{label:string, value:number|null, fallback:number, busy:boolean, update:(value:number|null)=>void}} */
    let { label, value, fallback, busy, update } = $props();
    /** @type {number|undefined} */
    let draft = $state();
    $effect(() => { draft = value ?? undefined; });
    const valid = $derived(draft == null || (Number.isInteger(draft) && draft >= 0 && draft <= 2147483647));
</script>

<form class="flex flex-wrap items-end gap-2" onsubmit={event => {
    event.preventDefault();
    if (!busy && valid && (draft ?? null) !== value) update(draft ?? null);
}}>
    <label class="flex flex-col gap-1 text-xs text-gray-700">
        <span>{label}</span>
        <input type="number" step="1" min="0" max="2147483647" bind:value={draft} disabled={busy}
            placeholder={String(fallback)} class="w-24 rounded-md border border-gray-300 p-2 text-sm text-gray-900" />
    </label>
    <button class="rounded-md bg-brand px-3 py-2 text-sm font-medium text-white disabled:opacity-50"
        disabled={busy || !valid || (draft ?? null) === value}>{$_('publicationQuota.save')}</button>
    {#if value !== null}
        <button type="button" class="px-2 py-2 text-sm text-brand underline" disabled={busy}
            onclick={() => update(null)}>{$_('publicationQuota.reset')}</button>
    {/if}
    {#if !valid}<span role="alert" class="text-sm text-red-800">{$_('publicationQuota.invalid')}</span>{/if}
</form>
