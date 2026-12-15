<script lang="ts">
    import { _ } from '$lib/i18n';
    import { apiJson } from '$lib/services/apiClient';

    let { orgSlug = null }: { orgSlug?: string | null } = $props();
    type Policy = 'inherited' | 'restricted' | 'blocked' | 'invalid';
    let policy = $state<Policy | null>(null);
    let plugins = $state<string[]>([]);
    let loading = $state(false);
    let failed = $state(false);
    let request: AbortController | undefined;

    function clear() {
        plugins = [];
        policy = null;
        failed = false;
    }

    $effect(() => {
        // A platform administrator can switch schools while the manager is answering.
        void orgSlug;
        clear();
        loading = false;
        return () => request?.abort();
    });

    async function check() {
        if (loading) return;
        const suffix = orgSlug ? '?org=' + encodeURIComponent(orgSlug) : '';
        request = new AbortController();
        const { signal } = request;
        loading = true;
        clear();
        try {
            const result = await apiJson('/admin/org-admin/settings/library-plugins' + suffix, { signal });
            if (signal.aborted) return;
            if (!['inherited', 'restricted', 'blocked', 'invalid'].includes(result?.plugin_policy)
                || !Array.isArray(result.plugins)
                || !result.plugins.every((name: unknown) => typeof name === 'string' && name.trim())) {
                failed = true;
                return;
            }
            policy = result.plugin_policy;
            plugins = result.plugins;
        } catch {
            if (!signal.aborted) failed = true;
        } finally {
            if (!signal.aborted) loading = false;
        }
    }
</script>

<section class="bg-white shadow rounded-lg mb-6 px-4 py-5 sm:p-6" aria-labelledby="library-plugins-title">
    <div class="flex flex-wrap gap-3 justify-between items-center">
        <h3 id="library-plugins-title" class="text-lg font-medium text-gray-900">{$_('libraryPlugins.title')}</h3>
        <button type="button" class="rounded border border-gray-300 px-3 py-2 text-sm text-brand hover:bg-gray-50 disabled:opacity-60"
            onclick={check} disabled={loading}>
            {loading ? $_('libraryPlugins.loading') : policy ? $_('libraryPlugins.refresh') : $_('libraryPlugins.check')}
        </button>
    </div>
    {#if failed}
        <p class="mt-3 text-red-700" role="alert">{$_('libraryPlugins.unavailable')}</p>
    {/if}
    <div class="text-sm text-gray-700" aria-live="polite">
        {#if policy}
            <p class="mt-3">
                {#if policy === 'blocked'}{$_('libraryPlugins.blocked')}
                {:else if policy === 'invalid'}{$_('libraryPlugins.invalid')}
                {:else if !plugins.length}{$_('libraryPlugins.empty')}
                {:else if policy === 'restricted'}{$_('libraryPlugins.restricted')}
                {:else}{$_('libraryPlugins.inherited')}{/if}
            </p>
            {#if plugins.length}
                <ul class="mt-2 list-disc ps-5 break-all">
                    {#each plugins as name}
                        <li><code>{name}</code></li>
                    {/each}
                </ul>
            {/if}
        {/if}
    </div>
</section>
