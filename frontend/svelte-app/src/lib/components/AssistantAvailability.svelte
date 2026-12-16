<script>
    import { _ } from '$lib/i18n';
    import { setAssistantEnabled } from '$lib/services/assistantService';

    /** @type {{assistant: {id:number|string, name:string, enabled?:boolean, published?:boolean},
     * editable?:boolean, onsaved: (enabled:boolean) => void}} */
    let { assistant, editable = true, onsaved } = $props();
    let saving = $state(false);
    let failed = $state(false);
    let enabled = $derived(assistant.enabled !== false);
    let locked = $derived(enabled && !!assistant.published);
    let action = $derived(enabled ? $_('assistantAvailability.disable') : $_('assistantAvailability.enable'));

    async function toggle() {
        if (saving || locked || !editable) return;
        const id = assistant.id;
        const next = !enabled;
        saving = true;
        failed = false;
        try {
            await setAssistantEnabled(id, next);
            if (assistant.id === id) onsaved(next);
        } catch {
            if (assistant.id === id) failed = true;
        } finally {
            saving = false;
        }
    }
</script>

<div class="inline-flex flex-wrap items-center gap-2 text-sm">
    <span class="rounded-full px-2 py-0.5 text-xs font-medium {enabled ? 'bg-slate-100 text-slate-700' : 'bg-red-100 text-red-900'}">
        {enabled ? $_('assistantAvailability.enabled') : $_('assistantAvailability.disabled')}
    </span>
    {#if editable}
        <button type="button" class="rounded border border-gray-300 bg-white px-2 py-1 text-xs font-medium text-gray-800 hover:bg-gray-100 disabled:cursor-not-allowed disabled:text-gray-500"
            aria-label={action + ' ' + assistant.name} aria-busy={saving}
            title={locked ? $_('assistantAvailability.unpublish') : action}
            disabled={saving || locked} onclick={toggle}>{action}</button>
    {/if}
    {#if failed}
        <span role="alert" class="text-red-800">{$_('assistantAvailability.failed')}</span>
    {/if}
</div>
