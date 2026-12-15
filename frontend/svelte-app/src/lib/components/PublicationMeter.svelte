<script>
    import { _ } from '$lib/i18n';
    /** @type {{usage: import('$lib/services/publicationQuotas').Usage, compact?: boolean}} */
    let { usage, compact = false } = $props();
    let count = $derived(usage.published_assistants_count);
    let limit = $derived(usage.max_published_assistants);
    let full = $derived(limit !== null && count >= limit);
    let close = $derived(limit !== null && !full && count * 5 >= limit * 4);
</script>

<div class="inline-flex flex-wrap items-center gap-2 text-sm" role="status">
    <span class="rounded-md px-2.5 py-1 font-medium tabular-nums {full ? 'bg-red-100 text-red-900' : close ? 'bg-amber-100 text-amber-900' : 'bg-slate-100 text-slate-700'}">
        {$_('publicationQuota.published')} {count}{#if limit !== null}/{limit}{:else} · {$_('publicationQuota.free')}{/if}
    </span>
    {#if full}
        <span class="text-red-800">{compact ? $_('publicationQuota.atLimit') : $_('publicationQuota.blocked')}</span>
    {/if}
</div>
