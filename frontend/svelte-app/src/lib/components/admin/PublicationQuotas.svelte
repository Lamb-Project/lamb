<script>
    import { onMount } from 'svelte';
    import { _ } from '$lib/i18n';
    import { getQuotas, setQuota } from '$lib/services/publicationQuotas';
    import PublicationMeter from '../PublicationMeter.svelte';
    import PublicationLimit from './PublicationLimit.svelte';

    /** @type {{org: string}} */
    let { org } = $props();
    /** @type {import('$lib/services/publicationQuotas').Organization | null} */
    let data = $state(null);
    let search = $state('');
    let filter = $state('');
    let busy = $state(false);
    let saved = $state(false);
    let error = $state('');

    /** @param {number} offset @param {{id:number|null, value:number|null}} [change] */
    async function refresh(offset, change) {
        if (busy) return;
        busy = true;
        saved = false;
        error = '';
        let changed = false;
        try {
            if (change) {
                await setQuota(org, change.id, change.value);
                changed = true;
            }
            data = await getQuotas(org, offset, filter);
            saved = changed;
        } catch (problem) {
            // Keep an unsaved draft, but do not offer stale controls after a successful change.
            if (changed || !change) data = null;
            error = problem instanceof Error ? problem.message : $_('publicationQuota.unavailable');
        } finally { busy = false; }
    }

    /** @param {number|null} id @param {number|null} value */
    function update(id, value) { void refresh(data?.offset ?? 0, { id, value }); }
    onMount(() => { void refresh(0); });
</script>

<section class="rounded-lg bg-white p-5 shadow space-y-4" aria-labelledby="publication-quotas-title" aria-busy={busy}>
    <h3 id="publication-quotas-title" class="text-lg font-medium text-gray-900">{$_('publicationQuota.heading')}</h3>
    <p class="text-sm text-gray-600">{$_('publicationQuota.explain')}</p>
    {#if error}<div role="alert" class="text-red-800">{error}</div>{/if}
    {#if saved}<p role="status" class="text-green-800">{$_('publicationQuota.saved')}</p>{/if}
    {#if data}
        <div class="space-y-2 bg-slate-50 p-4 rounded-lg">
            <PublicationLimit label={$_('publicationQuota.orgDefault')} value={data.organization_default}
                fallback={data.system_default} {busy} update={v => update(null,v)} />
            <p class="text-xs text-gray-700">{$_('publicationQuota.system')} · {data.system_default}</p>
        </div>
        <form class="flex flex-wrap gap-2" onsubmit={event => {
            event.preventDefault();
            filter = search.trim();
            void refresh(0);
        }}>
            <input type="search" bind:value={search} disabled={busy} maxlength="160" class="flex-1 rounded-md border border-gray-300 p-2 text-sm"
                placeholder={$_('publicationQuota.search')} aria-label={$_('publicationQuota.search')} />
            <button type="submit" class="text-sm font-medium text-brand px-3" disabled={busy}>{$_('publicationQuota.find')}</button>
        </form>
        <ul class="divide-y divide-gray-200">
            {#each data.users as person (person.id)}
                <li class="flex flex-wrap gap-4 py-4 items-center justify-between">
                    <div class="min-w-0 flex-1">
                        <p class="font-medium break-words">{person.name}</p>
                        <p class="text-xs break-all text-gray-600">{person.email}</p>
                    </div>
                    <div>
                        <PublicationMeter usage={person} compact />
                        {#if person.quota_source !== 'exempt'}
                            <p class="text-xs mt-1 text-slate-600">{$_('publicationQuota.' + person.quota_source)}</p>
                        {/if}
                    </div>
                    {#if person.quota_source !== 'exempt'}
                        <PublicationLimit label={$_('publicationQuota.override') + ' · ' + person.name}
                            value={person.user_override} fallback={data.max_published_assistants} {busy}
                            update={v => update(person.id,v)} />
                    {/if}
                </li>
            {:else}
                <li class="py-3 text-gray-600">{$_('publicationQuota.empty')}</li>
            {/each}
        </ul>
        {#if data.total > data.limit}
            <div class="flex justify-between gap-2 text-sm">
                <button disabled={busy || data.offset === 0} class="text-brand disabled:opacity-40"
                    onclick={() => data && refresh(Math.max(0, data.offset-data.limit))}>{$_('publicationQuota.previous')}</button>
                <span>{data.offset+1}–{data.offset+data.users.length} / {data.total}</span>
                <button disabled={busy || data.offset+data.limit >= data.total} class="text-brand disabled:opacity-40"
                    onclick={() => data && refresh(data.offset+data.limit)}>{$_('publicationQuota.next')}</button>
            </div>
        {/if}
    {:else if busy}
        <p role="status">{$_('publicationQuota.loading')}</p>
    {:else}
        <button class="text-brand underline" onclick={() => refresh(0)}>{$_('publicationQuota.retry')}</button>
    {/if}
</section>
