<script lang="ts">
    import { onMount } from 'svelte';
    import { _ } from '$lib/i18n';
    import { apiJson } from '$lib/services/apiClient';

    type Exclusion = { kind: string; id: number; origin: string };
    type Organization = { id: number; name: string; pending: boolean; origin: string | null;
        last: string | null; known: string[]; guess: string | null; excluded: Exclusion[] };
    const endpoint = '/admin/lms-origins';
    let organizations = $state<Organization[]>([]);
    let values = $state<Record<number, string>>({});
    let approved = $state<Record<number, boolean>>({});
    let saved = $state('');
    let error = $state('');
    let busy = $state(true);

    async function refresh(org?: Organization) {
        busy = true;
        saved = error = '';
        try {
            const response: { organizations: Organization[] } = org
                ? await apiJson(endpoint + '/' + org.id, { method: 'PUT',
                    body: JSON.stringify({ origin: values[org.id].trim(), confirmed: approved[org.id] }) })
                : await apiJson(endpoint);
            for (const next of response.organizations) {
                // Fill in the guess. Never replace what the administrator has typed.
                const before = organizations.find((o) => o.id === next.id)?.guess ?? '';
                if ((values[next.id] ?? '') === before && (next.guess ?? '') !== before) {
                    values[next.id] = next.guess ?? '';
                    approved[next.id] = false;
                }
            }
            organizations = response.organizations;
            if (org) {
                saved = org.name;
                window.dispatchEvent(new CustomEvent('lamb-lti-access-changed'));
            }
        } catch (e) {
            error = e instanceof Error ? e.message : $_(org ? 'ltiAccess.saveError' : 'ltiAccess.loadError');
        } finally { busy = false; }
    }

    onMount(() => { void refresh(); });
</script>

<section class="my-6 rounded-lg border border-gray-200 bg-white p-5 space-y-4" data-lms-origins>
    <div class="flex items-center justify-between gap-3">
        <h3 class="text-lg font-medium">{$_('ltiAccess.reviewTitle')}</h3>
        <button type="button" class="text-blue-700 underline" disabled={busy} onclick={() => refresh()}>{$_('ltiAccess.refresh')}</button>
    </div>
    {#if error}<p role="alert" class="text-red-700">{error}</p>{/if}
    {#if saved}<p role="status" class="text-green-700">{saved} · {$_('ltiAccess.saved')}</p>{/if}
    {#if !busy && !error && !organizations.length}<p>{$_('ltiAccess.done')}</p>{/if}
    {#each organizations as org (org.id)}
        <article class="rounded border border-gray-200 p-4 space-y-3" data-lms-org={org.id}>
            <h4 class="font-semibold">{org.name} · #{org.id}</h4>
            {#if org.pending}
                {#if org.last}
                    <p class="text-sm break-all" data-refused>{$_('ltiAccess.refused')} <code>{org.last}</code></p>
                {/if}
                {#if org.known.length}
                    <p class="text-sm break-all">{$_('ltiAccess.known')} <code>{org.known.join(', ')}</code></p>
                {/if}
                {#if org.guess}<p class="text-sm" data-guess>{$_('ltiAccess.guess')}</p>{/if}
                <label class="block text-sm">{$_('ltiAccess.typeLabel')}
                    <input type="text" class="block w-full max-w-lg border rounded p-2" maxlength="255"
                        disabled={busy} value={values[org.id] || ''} autocomplete="off"
                        oninput={(e) => { values[org.id] = e.currentTarget.value; approved[org.id] = false; }} />
                </label>
                <p class="rounded bg-amber-50 text-amber-950 p-3 text-sm">{$_('ltiAccess.warning')}</p>
                <label class="flex items-center gap-2 text-sm"><input type="checkbox" disabled={busy || !values[org.id]?.trim()}
                    bind:checked={approved[org.id]} /> {$_('ltiAccess.confirm')}</label>
                <button type="button" class="rounded bg-brand px-4 py-2 text-white disabled:opacity-50"
                    disabled={busy || !approved[org.id] || !values[org.id]?.trim()} onclick={() => refresh(org)}>
                    {$_('ltiAccess.assign')}
                </button>
            {:else}
                <p>{$_('ltiAccess.lockedTo')} <code>{org.origin}</code></p>
            {/if}
            {#if org.excluded.length}
                <h5 class="font-medium">{$_('ltiAccess.excluded')}</h5>
                <ul class="text-sm" data-lms-excluded>
                    {#each org.excluded as record}
                        <li>{$_('ltiAccess.' + record.kind)} #{record.id} · <code>{record.origin}</code></li>
                    {/each}
                </ul>
            {/if}
        </article>
    {/each}
</section>
