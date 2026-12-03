<script>
    import { createSession } from '$lib/services/aacService';
    import { showSession, sidebarBusy } from '$lib/stores/aacStore.svelte';

    /** @type {{mode: 'admin'|'org-admin', org?: string|null}} */
    let { mode, org = null } = $props();
    let busy = $state(false);
    let error = $state('');

    async function open() {
        if (busy || $sidebarBusy) return;
        busy = true;
        error = '';
        try {
            const session = await createSession({administration: {mode, ...(org ? {org} : {})}});
            showSession(session.id, session.title);
        } catch (problem) {
            error = problem instanceof Error ? problem.message : 'The administrative session could not be opened.';
        } finally {
            busy = false;
        }
    }
</script>

<div>
    <button onclick={open} disabled={busy || $sidebarBusy}
        class="rounded-md border border-blue-200 bg-blue-50 px-3 py-2 text-sm text-blue-800 disabled:opacity-50">
        {busy ? 'Opening…' : `Open ${mode} LEGATUS`}
    </button>
    {#if error}<p role="alert" class="mt-1 text-sm text-red-700">{error}</p>{/if}
</div>
