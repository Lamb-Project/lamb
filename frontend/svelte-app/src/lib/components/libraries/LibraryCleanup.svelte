<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from '$lib/i18n';
    import { getCleanupStatus } from '$lib/services/libraryService';

    type State = 'pending' | 'retrying' | 'complete' | 'unknown';
    let { name, receipt, dismiss }: {
        name: string;
        receipt?: number;
        dismiss: () => void;
    } = $props();

    const controller = new AbortController();
    const delays = [600, 1200, 2500, 5000, 10_000, 20_000];
    let phase = $state<State>('pending');
    let manual = $state(false);
    let timer: ReturnType<typeof setTimeout>;
    let attempt = 0;

    function schedule() {
        if (attempt < delays.length) timer = setTimeout(check, delays[attempt++]);
        else manual = true;
    }

    async function check() {
        if (!receipt || controller.signal.aborted) return;
        manual = false;
        try {
            const result = await getCleanupStatus(receipt, controller.signal);
            if (controller.signal.aborted) return;
            if (result !== 'complete' && result !== 'pending' && result !== 'retrying') {
                phase = 'unknown';
                manual = true;
                return;
            }
            phase = result;
            if (phase !== 'complete') schedule();
        } catch {
            if (controller.signal.aborted) return;
            phase = 'unknown';
            manual = true;
        }
    }

    onMount(() => {
        if (receipt) schedule();
        else phase = 'unknown';
        return () => {
            clearTimeout(timer);
            controller.abort();
        };
    });
</script>

<div class="flex flex-wrap items-center gap-3 px-4 py-3 text-sm {phase === 'complete' ? 'bg-green-50 text-green-800' : 'bg-blue-50 text-blue-900'}">
    <p role="status" aria-atomic="true" class="min-w-0 flex-1 break-words">
        {$_(`libraryCleanup.${phase}`, { values: { name } })}
    </p>
    {#if manual}
        <button type="button" class="underline" onclick={check}>{$_('libraryCleanup.check')}</button>
    {/if}
    <button type="button" class="underline" onclick={dismiss}>{$_('libraryCleanup.dismiss')}</button>
</div>
