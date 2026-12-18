<script lang="ts">
    import { locale } from '$lib/i18n';
    import { directoryPage, type DirectoryPage, type DirectoryTeam } from '$lib/services/teams';
    import { teamText } from '$lib/utils/teams';

    let { org, token }: { org: string; token: string } = $props();
    const limit = 20;
    const t = $derived(teamText($locale));
    let open = $state(false);
    let query = $state('');
    let search = $state('');
    let selected = $state<DirectoryTeam | null>(null);
    let teamOffset = $state(0);
    let memberOffset = $state(0);
    let revision = $state(0);
    let result = $state.raw<DirectoryPage | null>(null);
    let failed = $state(false);
    const offset = $derived(selected ? memberOffset : teamOffset);

    function turn(target: number) {
        if (selected) memberOffset = target;
        else teamOffset = target;
    }

    $effect(() => {
        void revision;
        result = null;
        failed = false;
        if (!open) return;
        const controller = new AbortController();
        const timer = setTimeout(() => {
            controller.abort();
            failed = true;
        }, 20000);
        const first = offset;
        directoryPage(org, token, selected?.team_id, search, first, limit, controller.signal)
            .then(page => {
                if (controller.signal.aborted) return;
                // A removal can make the last page disappear while we browse.
                if (first && first >= page.total) turn(Math.floor(Math.max(0, page.total - 1) / limit) * limit);
                else result = page;
            })
            .catch(() => { if (!controller.signal.aborted) failed = true; })
            .finally(() => clearTimeout(timer));
        return () => { controller.abort(); clearTimeout(timer); };
    });
</script>

<div class="mt-4 border-t border-gray-200 pt-4" data-team-directory>
    <button type="button" class="font-semibold text-brand hover:underline" aria-expanded={open}
        onclick={() => { open = !open; selected = null; }}>
        <span aria-hidden="true">{open ? '▾' : '▸'}</span> {t.directory}
    </button>
    {#if open}
        {#if selected}
            <div class="mt-3 flex flex-wrap items-center justify-between gap-2">
                <h4 class="min-w-0 break-words font-semibold">{selected.name}</h4>
                <button type="button" class="text-sm text-brand underline" onclick={() => selected = null}>
                    {t.back}
                </button>
            </div>
        {:else}
            <p class="mt-1 text-sm text-gray-600">{t.directoryHint}</p>
            <form class="mt-3 flex flex-wrap items-center gap-2" onsubmit={event => {
                event.preventDefault();
                teamOffset = 0;
                search = query.trim();
                revision++;
            }}>
                <input type="search" aria-label={t.name} placeholder={t.name} bind:value={query}
                    maxlength="100" class="min-w-0 rounded border-gray-300 text-sm" />
                <button class="rounded bg-brand px-3 py-2 text-sm text-white" type="submit">{t.find}</button>
            </form>
        {/if}

        {#if failed}
            <p class="mt-3 text-sm text-red-700" role="alert">
                {t.error} <button type="button" class="underline" onclick={() => revision++}>{t.retry}</button>
            </p>
        {:else if !result}
            <p class="mt-3 text-sm" role="status">{t.busy}</p>
        {:else if !result.total}
            <p class="mt-3 text-sm" role="status">{t.noTeams}</p>
        {:else}
            <ul class="mt-2 divide-y divide-gray-200" aria-label={selected ? t.people : t.teams}>
                {#each result.rows as row}
                    <li>
                        {#if 'team_id' in row}
                            <button type="button" class="flex w-full items-center justify-between gap-4 py-3 text-left hover:bg-gray-50"
                                onclick={() => { selected = row; memberOffset = 0; }}>
                                <span class="min-w-0 break-words font-medium text-brand underline">{row.name}</span>
                                <span class="shrink-0 text-sm text-gray-600">{t.people} · {row.member_count}</span>
                            </button>
                        {:else}
                            <div class="flex items-center justify-between gap-4 py-2">
                                <bdi class="min-w-0 break-words">{row.display_name}</bdi>
                                <span class="shrink-0 text-sm text-gray-600">{row.role === 'owner' ? t.owner : t.member}</span>
                            </div>
                        {/if}
                    </li>
                {/each}
            </ul>
            {#if result.total > limit}
                <div class="flex flex-wrap items-center justify-between gap-3 border-t pt-3 text-sm">
                    <button class="text-brand disabled:text-gray-400" type="button" disabled={!offset}
                        onclick={() => turn(offset - limit)}>{t.previous}</button>
                    <span role="status">{offset + 1}–{offset + result.rows.length} / {result.total}</span>
                    <button class="text-brand disabled:text-gray-400" type="button" disabled={offset + limit >= result.total}
                        onclick={() => turn(offset + limit)}>{t.next}</button>
                </div>
            {/if}
        {/if}
    {/if}
</div>
