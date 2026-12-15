<script lang="ts">
    import { _ } from '$lib/i18n';

    type Warning = {
        skipped: number;
        total: number;
        reason: string;
        requested: string;
        source: string;
        video: string;
    };
    let { warning }: { warning: Warning } = $props();
    let reason = $derived(['translation', 'limited', 'missing'].includes(warning.reason)
        ? warning.reason : 'unavailable');
</script>

<div role="status" data-caption-warning={reason}
    class="mt-2 mb-3 min-w-48 max-w-md whitespace-normal break-words rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
    {#if warning.total > 1}
        <p class="font-semibold">{$_('knowledgeBases.captions.skipped', {
            values: { skipped: warning.skipped, total: warning.total }
        })}</p>
    {/if}
    {#if warning.video}
        <p>{$_('knowledgeBases.captions.video', { values: { video: warning.video } })}</p>
    {/if}
    <p>{$_('knowledgeBases.captions.' + reason, { values: { requested: warning.requested } })}</p>
    {#if warning.source}
        <p class="mt-1 font-medium">{$_('knowledgeBases.captions.source', { values: { source: warning.source } })}</p>
    {/if}
</div>
