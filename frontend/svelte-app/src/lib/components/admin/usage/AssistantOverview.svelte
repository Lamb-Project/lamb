<script lang="ts">
    import { _ } from '$lib/i18n';
    import { apiJson } from '$lib/services/apiClient';
    import { endpoint, parseSummary, type Summary } from './usage';
    import Usage from './Usage.svelte';

    let { token, orgSlug, organization, system, share, revision }: {
        token: string | null;
        orgSlug: string | null;
        organization?: string;
        system: boolean;
        share: (item: Summary) => void;
        revision: number;
    } = $props();

    // A profile refresh replaces the user store object but may keep the same session.
    const session = $derived(token);
    let showAll = $state(false);
    let all = $derived(system && showAll);
    let refresh = $state(0);
    let loading = $state(true);
    let failed = $state(false);
    let items = $state.raw<Summary[]>([]);

    $effect(() => {
        // Pin both scope and account to the response that requested them.
        const scope = orgSlug, global = all, credential = session;
        void revision;
        void refresh;
        failed = false;
        items = [];
        if (!credential) {
            loading = false;
            failed = true;
            return;
        }
        loading = true;
        const controller = new AbortController();
        const timer = setTimeout(() => {
            controller.abort();
            failed = true;
            loading = false;
        }, 20000);
        apiJson(endpoint(scope, global), {
            token: credential, signal: controller.signal, cache: 'no-store'
        }).then(body => {
            if (!controller.signal.aborted) items = parseSummary(body, scope, global);
        }).catch(() => {
            if (!controller.signal.aborted) failed = true;
        }).finally(() => {
            clearTimeout(timer);
            if (!controller.signal.aborted) loading = false;
        });
        return () => { clearTimeout(timer); controller.abort(); };
    });
</script>

<section class="min-w-0 space-y-4 rounded-lg border border-gray-200 bg-white p-4 shadow-sm md:p-6">
    <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
            <h2 class="text-xl font-semibold text-gray-900">{$_('assistantUsage.title')}</h2>
            {#if !all && (organization || orgSlug)}
                <p class="text-sm text-gray-600">{organization || orgSlug}</p>
            {/if}
        </div>
        {#if system}
            <label class="flex items-center gap-2 text-sm">
                <input type="checkbox" bind:checked={showAll} />
                {$_('assistantUsage.allOrgs')}
            </label>
        {/if}
        <button type="button" class="rounded border border-gray-300 px-3 py-2 text-sm text-brand disabled:opacity-50"
            disabled={loading} onclick={() => refresh++}>
            {failed ? $_('assistantUsage.retry') : $_('assistantUsage.refresh')}
        </button>
    </div>
    {#if loading}
        <p role="status">{$_('assistantUsage.loading')}</p>
    {:else if failed}
        <p role="alert" class="text-red-700">{$_('assistantUsage.error')}</p>
    {/if}
    <div hidden={loading || failed}>
        <Usage {items} {all} {share} />
    </div>
</section>
