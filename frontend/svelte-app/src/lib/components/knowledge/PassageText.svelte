<script>
    import { _ } from '$lib/i18n';

    /** @type {{ title?: string, text: string, first?: number | null, last?: number | null }} */
    let { title = '', text, first, last } = $props();
</script>

<li class="rounded border border-gray-200 bg-white p-3">
    <p class="text-xs text-gray-500">
        {title}
        {#if first}
            {title ? '·' : ''}
            {first === last || !last
                ? $_('knowledge.page', { values: { page: first } })
                : $_('knowledge.pages', { values: { first, last } })}
        {/if}
    </p>
    <p class="mt-1 whitespace-pre-wrap break-words text-sm text-gray-900">{text}</p>
</li>
