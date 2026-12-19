<script lang="ts">
    import { onMount } from 'svelte';
    import TransferLimits from './TransferLimits.svelte';
    import { _ } from '$lib/i18n';
    import { apiFetch } from '$lib/services/apiClient';
    import { confirmed, kinds, observedMove, reasons, review,
        type Account, type Choice, type Review, type School } from './creatorMove';

    let { account, schools, loading, token, close, reloadSchools, refresh }: {
        account: Account;
        schools: School[];
        loading: boolean;
        token: string | null;
        close: () => void;
        reloadSchools: () => void;
        refresh: () => Promise<boolean>;
    } = $props();

    let dialog: HTMLDialogElement;
    const controller = new AbortController();
    let target = $state('');
    let preserve = $state(false);
    let includeUsage = $state(true);
    let strategy = $state<'rename' | 'fail'>('rename');
    let plan = $state<Review | null>(null);
    let phase = $state<'pick' | 'review' | 'changed' | 'unavailable' | 'unknown' | 'done' | 'observed'>('pick');
    let busy = $state(false);
    let stale = $state(false);
    let unconfirmed = $state(false);
    let options = $derived(schools.filter(s => s.slug !== account.organization.slug));
    let selected = $derived(options.find(o => o.slug === target));
    let complete = $derived(phase === 'done' || phase === 'observed');
    const address = () => '/admin/users/' + account.id;

    onMount(() => {
        dialog.showModal();
        return () => { controller.abort(); dialog.close(); };
    });

    function choices(): Choice {
        return { target_organization_slug: target, preserve_admin_role: preserve,
            conflict_strategy: strategy, migrate_resources: {usage_logs: includeUsage} };
    }

    function reset() {
        plan = null;
        phase = 'pick';
    }

    function request(path: string, data?: object) {
        if (!token) throw new Error('Missing session');
        return apiFetch(address() + path, { token, method: data ? 'POST' : 'GET',
            signal: path === '/move' ? undefined : controller.signal,
            headers: data ? {'Content-Type': 'application/json'} : {},
            body: data ? JSON.stringify(data) : undefined });
    }

    async function check() {
        if (!selected || busy || complete || phase === 'unknown') return;
        const to = selected;
        const choice = choices();
        reset();
        busy = true;
        try {
            const response = await request('/move/preview', choice);
            if (!response.ok) {
                phase = response.status === 409 ? 'changed' : 'unavailable';
                return;
            }
            plan = review(await response.json(), account, choice, to);
            phase = 'review';
        } catch { phase = 'unavailable'; }
        finally { busy = false; }
    }

    async function refreshDirectory() {
        try { stale = !(await refresh()); }
        catch { stale = true; }
    }

    async function save() {
        if (!plan?.can_move || phase !== 'review' || busy || !selected || selected.id !== plan.destination.id) return;
        const current = plan;
        busy = true;
        try {
            const response = await request('/move', {...choices(), preview_id: current.preview_id});
            if (response.status === 409 || response.status === 422) {
                reset();
                phase = 'changed';
                return;
            }
            if (!response.ok || !confirmed(await response.json(), current)) {
                phase = 'unknown';
                return;
            }
            phase = 'done';
            await refreshDirectory();
        } catch { phase = 'unknown'; }
        finally { busy = false; }
    }

    async function verify() {
        if (busy || !plan || phase !== 'unknown') return;
        busy = true;
        try {
            unconfirmed = false;
            const response = await request('/profile');
            if (response.ok && observedMove(await response.json(), plan)) {
                phase = 'observed';
                await refreshDirectory();
            }
        } catch { phase = 'unknown'; }
        finally {
            unconfirmed = phase === 'unknown';
            busy = false;
        }
    }

    async function refreshOnly() {
        if (busy || !complete) return;
        busy = true;
        await refreshDirectory();
        busy = false;
    }
</script>

<dialog bind:this={dialog} aria-labelledby="creator-move-title"
    class="m-auto w-[min(94vw,35rem)] max-h-[92dvh] rounded-xl p-0 text-gray-800 shadow-xl backdrop:bg-gray-950/40"
    oncancel={event => { event.preventDefault(); if (!busy) close(); }}>
    <div class="space-y-4 p-5 sm:p-6" aria-busy={busy}>
        <header>
            <h2 class="text-xl font-semibold" id="creator-move-title">{$_('creatorMove.title')}</h2>
            <p class="mt-1 break-all text-sm">{account.email}</p>
            <p class="text-sm text-gray-600">{account.organization.name} ({account.organization.slug})</p>
        </header>

        {#if complete && plan}
            <p role="status" class="rounded-md bg-green-50 p-3 text-green-900">
                {phase === 'done' ? $_('creatorMove.done') : $_('creatorMove.observed')}
                <strong>{plan.destination.name} ({plan.destination.slug})</strong>
            </p>
            {#if stale}
                <p role="alert">{$_('creatorMove.stale')}</p>
                <button class="text-brand underline" onclick={refreshOnly} disabled={busy}>{$_('creatorMove.reload')}</button>
            {/if}
        {:else if phase === 'unknown'}
            <p role="alert" class="rounded-md bg-amber-50 p-3 text-amber-950">{$_('creatorMove.unknown')}</p>
            {#if unconfirmed}<p role="status">{$_('creatorMove.unconfirmed')}</p>{/if}
            <button class="text-brand underline" onclick={verify} disabled={busy}>{$_('creatorMove.verify')}</button>
        {:else}
            <fieldset disabled={busy || loading} class="min-w-0 space-y-3 text-sm">
                <label class="block font-medium">{$_('creatorMove.target')}
                    <select class="mt-1 block w-full rounded-md border border-gray-300 p-2" bind:value={target} onchange={reset}>
                        <option value="">{$_('creatorMove.choose')}</option>
                        {#each options as org (org.id)}
                            <option value={org.slug}>{org.name} ({org.slug})</option>
                        {/each}
                    </select>
                </label>
                {#if !options.length && !loading}
                    <button class="text-brand underline" onclick={reloadSchools}>{$_('creatorMove.reloadSchools')}</button>
                {/if}
                <label class="block">{$_('creatorMove.conflict')}
                    <select class="mt-1 block w-full rounded-md border border-gray-300 p-2" bind:value={strategy} onchange={reset}>
                        <option value="rename">{$_('creatorMove.rename')}</option>
                        <option value="fail">{$_('creatorMove.stop')}</option>
                    </select>
                </label>
                {#if account.organization_role === 'admin' || account.organization_role === 'owner'}
                    <label class="flex items-start gap-2"><input type="checkbox" class="mt-1" bind:checked={preserve} onchange={reset} />
                        {$_('creatorMove.preserve')}</label>
                {/if}
                <label class="flex items-start gap-2"><input type="checkbox" class="mt-1" bind:checked={includeUsage} onchange={reset} />
                    {$_('creatorMove.includeUsage')}</label>
                <p class="text-gray-600">{$_('creatorMove.limit')}</p>
            </fieldset>
            {#if phase === 'review' && plan}
                <section aria-live="polite" class="space-y-2 rounded-md bg-gray-50 p-3 text-sm">
                    <p class="break-words font-medium">{plan.source.name} → {plan.destination.name}
                        ({$_('creatorMove.' + plan.destination_role)})</p>
                    <dl class="grid grid-cols-[1fr_auto] gap-x-4">
                        {#each kinds as kind}
                            {#if plan.counts[kind] > 0}
                                <dt>{$_('creatorMove.' + kind)}</dt><dd class="tabular-nums">{plan.counts[kind]}</dd>
                            {/if}
                        {/each}
                    </dl>
                    <TransferLimits policy={plan.publication_policy} />
                    {#if !includeUsage && plan.counts.usage_logs}<p>{$_('creatorMove.keepUsage')}</p>{/if}
                    {#if plan.can_move && (plan.conflicts.assistants || plan.conflicts.prompt_templates)}
                        <p>{$_('creatorMove.renameWarning')}</p>
                    {/if}
                    {#if plan.last_admin}<p class="font-medium text-amber-900">{$_('creatorMove.last')}</p>{/if}
                    {#if !plan.can_move}
                        <div role="alert" class="text-red-800">
                            <strong>{$_('creatorMove.blocked')}</strong>
                            <ul class="list-disc ps-4">
                                {#each reasons(plan.blockers) as reason}
                                    <li>{$_('creatorMove.' + reason)}</li>
                                {/each}
                            </ul>
                        </div>
                    {/if}
                </section>
            {:else if phase === 'changed' || phase === 'unavailable'}
                <p role="alert" class="text-red-800">{phase === 'changed' ? $_('creatorMove.changed') : $_('creatorMove.unavailable')}</p>
            {/if}
        {/if}

        <div class="flex flex-wrap justify-end gap-3">
            <button class="rounded-md border px-3 py-2" onclick={close} disabled={busy}>{$_('creatorMove.close')}</button>
            {#if !complete && phase !== 'unknown'}
                {#if phase === 'review' && plan?.can_move}
                    <button class="rounded-md bg-brand px-3 py-2 text-white disabled:opacity-50" onclick={save}
                        disabled={busy || selected?.id !== plan.destination.id}>{$_('creatorMove.confirm')}</button>
                {:else}
                    <button class="rounded-md bg-brand px-3 py-2 text-white disabled:opacity-50" onclick={check}
                        disabled={busy || loading || !selected}>{$_('creatorMove.preview')}</button>
                {/if}
            {/if}
        </div>
    </div>
</dialog>
