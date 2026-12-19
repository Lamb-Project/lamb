<script lang="ts">
    import { onMount } from 'svelte';
    import TransferLimits from './TransferLimits.svelte';
    import { _ } from '$lib/i18n';
    import { apiFetch } from '$lib/services/apiClient';
    import { kinds, mayMove, mayRemove, preview, receipt,
        type School, type Preview, type Receipt, type Strategy } from './migration';

    let { source, schools, token, close, refresh }: {
        source: School;
        schools: School[];
        token: string | null;
        close: () => void;
        refresh: () => Promise<boolean>;
    } = $props();

    let dialog: HTMLDialogElement;
    const controller = new AbortController();
    let target = $state('');
    let strategy: Strategy = $state('rename');
    let preserve = $state(false);
    let remove = $state(false);
    let validating = $state(false);
    let submitting = $state(false);
    let updating = $state(false);
    let stale = $state(false);
    let plan = $state<Preview | null>(null);
    let report = $state<Receipt | null>(null);
    let problem = $state<'validationError' | 'conflict' | 'unknown' | null>(null);
    let busy = $derived(validating || submitting);
    let destination = $derived(schools.find(o => o.slug === target && !o.is_system && o.slug !== source.slug));
    let canRemove = $derived(!!plan && mayRemove(plan, strategy));
    let deleting = $derived(remove && canRemove);
    let canMove = $derived(!!token && !!destination && !busy && !report && !problem
        && mayMove(plan, source.slug, target, strategy, deleting));

    onMount(() => {
        dialog.showModal();
        return () => { controller.abort(); dialog.close(); };
    });

    function reset() {
        plan = null;
        problem = null;
        preserve = remove = false;
        strategy = 'rename';
    }

    function request(path: string, payload: object) {
        if (!token) throw new Error('Missing session');
        return apiFetch('/admin/organizations/' + encodeURIComponent(source.slug) + '/' + path, {
            token, method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload), signal: path === 'migration/validate' ? controller.signal : undefined
        });
    }

    async function validate() {
        if (busy || !destination || report || problem === 'unknown') return;
        reset();
        const from = source.slug;
        const to = target;
        validating = true;
        try {
            const response = await request('migration/validate', { target_organization_slug: to });
            if (!response.ok) throw new Error('Validation failed');
            const result = preview(await response.json(), from, to);
            if (!controller.signal.aborted && from === source.slug && to === target) plan = result;
        } catch {
            if (!controller.signal.aborted) problem = 'validationError';
        } finally {
            validating = false;
        }
    }

    async function reload() {
        if (updating) return;
        updating = true;
        try { stale = !(await refresh()); }
        catch { stale = true; }
        finally { updating = false; }
    }

    async function execute() {
        if (!canMove || submitting || !plan) return;
        const policy = plan.publication_policy;
        submitting = true;
        const retire = deleting;
        // A preview authorizes one attempt. A lost response must never repeat an acknowledged write.
        plan = null;
        try {
            const response = await request('migrate', {
                target_organization_slug: target, conflict_strategy: strategy,
                preserve_admin_roles: preserve, delete_source: retire, publication_policy: policy
            });
            if (response.status === 409 || response.status === 400 || response.status === 422) {
                problem = 'conflict';
                return;
            }
            if (!response.ok) throw new Error('Migration unconfirmed');
            report = receipt(await response.json(), retire);
        } catch {
            problem = 'unknown';
        } finally {
            submitting = false;
        }
        await reload();
    }

    const named = new Set([
        ...kinds, 'roles', 'assistants_renamed', 'templates_renamed', 'assistants_skipped', 'templates_skipped',
        'lti_activities', 'lti_creator_accounts', 'token_dealer_activities', 'creator_teams', 'rubrics', 'collections',
        'libraries', 'library_items', 'notepads', 'kb_server_mismatch', 'lti13_registrations', 'access_keys',
        'publication_limits', 'teacher_keys', 'org_admin_keys', 'system_admin_keys', 'call_log', 'prompt_filter_states'
    ]);
</script>

{#snippet counts(data: Record<string, number>, keys: readonly string[])}
    <dl class="my-2 space-y-1 text-sm">
        {#each keys as key}
            <div class="flex items-start justify-between gap-4">
                <dt class="break-words">{named.has(key) ? $_('admin.organizations.transfer.' + key) : key}</dt>
                <dd class="font-semibold tabular-nums">{data[key]}</dd>
            </div>
        {/each}
    </dl>
{/snippet}

<dialog bind:this={dialog} aria-labelledby="migration-title" data-testid="migration"
    oncancel={(event) => { event.preventDefault(); if (!submitting) close(); }}
    class="m-auto w-[94vw] max-w-xl max-h-[90dvh] rounded-lg border-0 p-0 text-gray-800 shadow-xl backdrop:bg-black/50">
    <div class="sticky top-0 z-10 flex items-center justify-between gap-3 bg-white px-5 py-3 border-b">
        <h2 id="migration-title" class="text-xl font-semibold">{$_('admin.organizations.migration.title')}</h2>
        <button type="button" class="p-2 text-sm text-blue-700" disabled={submitting} onclick={close}>{$_('common.close')}</button>
    </div>
    <div class="space-y-4 p-5 break-words">
        <p>{$_('admin.organizations.transfer.source')} <strong>{source.name} ({source.slug})</strong></p>
        {#if report}
            <section role="status" class="rounded bg-green-50 p-4 text-green-900">
                <h3 class="font-semibold">{$_('admin.organizations.migration.success')}</h3>
                <p>{$_('admin.organizations.transfer.moved', { values: { from: source.slug, to: target } })}</p>
                {@render counts(report.resources_migrated, [...kinds, 'roles'])}
                {@render counts(report.conflicts_resolved, Object.keys(report.conflicts_resolved).filter(k => report?.conflicts_resolved[k]))}
                <p>{report.source_deleted ? $_('admin.organizations.transfer.removed') : $_('admin.organizations.transfer.kept')}</p>
            </section>
            {#if Object.keys(report.retained_resources).length}
                <h3 class="font-semibold">{$_('admin.organizations.transfer.retained')}</h3>
                {@render counts(report.retained_resources, Object.keys(report.retained_resources))}
            {/if}
            {#if report.warnings.length}
                <ul class="list-disc pl-5 text-sm text-amber-900">
                    {#each report.warnings as warning}<li>{warning}</li>{/each}
                </ul>
            {/if}
        {:else if problem === 'unknown'}
            <p>{$_('admin.organizations.migration.targetOrg')} <strong>{target}</strong></p>
            <p role="alert" class="rounded bg-amber-50 p-3 text-amber-900">{$_('admin.organizations.transfer.unknown')}</p>
        {:else}
            <label for="target_org_slug" class="block font-medium">{$_('admin.organizations.migration.targetOrg')}</label>
            <select id="target_org_slug" class="w-full rounded border p-2" bind:value={target} onchange={reset} disabled={busy}>
                <option value="">{$_('admin.organizations.migration.selectTarget')}</option>
                {#each schools.filter(s => !s.is_system && s.slug !== source.slug) as school}
                    <option value={school.slug}>{school.name} ({school.slug})</option>
                {/each}
            </select>
            <button type="button" class="rounded bg-blue-700 px-4 py-2 text-white disabled:opacity-50"
                disabled={!destination || !token || busy} onclick={validate}>
                {validating ? $_('admin.organizations.migration.validating') : $_('admin.organizations.migration.validate')}
            </button>
            {#if problem}
                <p role="alert" class="rounded bg-red-50 p-3 text-red-800">{$_('admin.organizations.transfer.' + problem)}</p>
            {:else if submitting}
                <p role="status">{$_('admin.organizations.migration.migrating')}</p>
            {:else if plan && !plan.can_migrate}
                <section role="alert" class="rounded bg-amber-50 p-4 text-amber-900">
                    <p class="font-semibold">{$_('admin.organizations.transfer.blocked')}</p>
                    {@render counts(plan.blocking_resources, Object.keys(plan.blocking_resources))}
                    <TransferLimits policy={plan.publication_policy} />
                </section>
            {:else if plan}
                <section class="rounded bg-blue-50 p-4">
                    <h3 class="font-semibold">{$_('admin.organizations.transfer.move', { values: { from: plan.from, to: plan.to } })}</h3>
                    {@render counts(plan.resources, kinds)}
                    <TransferLimits policy={plan.publication_policy} />
                    {#if Object.keys(plan.retained_resources).length}
                        <h4 class="mt-4 font-medium">{$_('admin.organizations.transfer.retained')}</h4>
                        {@render counts(plan.retained_resources, Object.keys(plan.retained_resources))}
                    {/if}
                </section>
                {@const clashing = plan.conflicts.assistants.length + plan.conflicts.templates.length}
                {#if clashing}
                    <h3 class="font-semibold text-amber-900">{$_('admin.organizations.migration.conflicts')} ({clashing})</h3>
                    {#each ['assistants', 'templates'] as key}
                        {@const entries = key === 'assistants' ? plan.conflicts.assistants : plan.conflicts.templates}
                        {#if entries.length}
                            <h4>{$_('admin.organizations.transfer.' + key)} ({entries.length})</h4>
                            <ul class="list-disc pl-5 text-sm">
                                {#each entries.slice(0, 3) as item}<li>{item.name} (#{item.id})</li>{/each}
                                {#if entries.length > 3}<li>{$_('admin.organizations.transfer.more', { values: { n: entries.length - 3 } })}</li>{/if}
                            </ul>
                        {/if}
                    {/each}
                {/if}
                <label for="conflict_strategy" class="block font-medium">{$_('admin.organizations.migration.conflictStrategy')}</label>
                <select id="conflict_strategy" class="w-full rounded border p-2" bind:value={strategy} onchange={() => remove = false}>
                    {#each ['rename', 'skip', 'fail'] as choice}
                        <option value={choice}>{$_('admin.organizations.migration.' + choice)}</option>
                    {/each}
                </select>
                {#if clashing}
                    <p class="text-sm text-amber-900" role="status">{$_('admin.organizations.transfer.' + strategy)}</p>
                {/if}
                <label class="block">
                    <input type="checkbox" id="preserve_admin_roles" bind:checked={preserve} />
                    {$_('admin.organizations.migration.preserveAdminRoles')}
                </label>
                <p class="text-sm">{$_('admin.organizations.migration.preserveAdminRolesHint')} {$_('admin.organizations.transfer.keptRoles')}</p>
                <label class="block">
                    <input type="checkbox" id="delete_source" disabled={!canRemove}
                        checked={deleting} onchange={(e) => remove = e.currentTarget.checked} />
                    {$_('admin.organizations.migration.deleteSource')}
                </label>
                <p class="text-sm text-amber-900">
                    {canRemove ? $_('admin.organizations.migration.deleteSourceHint') : $_('admin.organizations.transfer.mustKeep')}
                </p>
                <div class="flex flex-wrap justify-end gap-3 border-t pt-4">
                    <button type="button" onclick={close}>{$_('admin.organizations.migration.cancel')}</button>
                    <button type="button" class="rounded bg-blue-700 px-4 py-2 text-white disabled:opacity-50"
                        onclick={execute} disabled={!canMove}>{$_('admin.organizations.migration.execute')}</button>
                </div>
            {/if}
        {/if}
        {#if stale}
            <p role="alert">{$_('admin.organizations.transfer.refreshError')}</p>
            <button type="button" class="font-semibold text-blue-700" disabled={updating} onclick={reload}>{$_('common.retry')}</button>
        {/if}
    </div>
</dialog>
