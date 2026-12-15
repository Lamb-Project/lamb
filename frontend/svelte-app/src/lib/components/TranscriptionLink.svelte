<script lang="ts">
    import { onMount } from 'svelte';
    import { base } from '$app/paths';
    import { locale } from 'svelte-i18n';
    import { speechServices } from '$lib/services/transcription';
    import { transcriptionText } from '$lib/utils/transcriptionText';

    let { close }: {close: () => void} = $props();
    let enabled = $state(false);
    onMount(() => {
        const controller = new AbortController();
        speechServices(controller.signal).then(items => enabled = items.length > 0).catch(() => {});
        return () => controller.abort();
    });
</script>

{#if enabled}
    <a href="{base}/transcription" onclick={close} data-transcribe
       class="block px-4 py-3 text-sm font-medium text-gray-700 hover:text-[#2271b3] hover:bg-gray-50">
        {transcriptionText($locale).title}
    </a>
{/if}
