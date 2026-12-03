<script>
    import { afterNavigate } from '$app/navigation';
    import { base } from '$app/paths';
    import { page } from '$app/stores';
    import { onMount } from 'svelte';
    import { apiJson } from '$lib/services/apiClient';

    /** @type {any} */
    let proposal = $state(null);
    let loadedId = $state('');
    let busy = $state(false);
    let error = $state('');
    /** @type {string[]} */
    let acknowledged = $state([]);
    let now = $state(Date.now() / 1000);
    const root = '/admin/control/changes/';
    const expired = $derived(proposal?.status === 'pending' && now >= (proposal.review_expires_at || proposal.expires_at));
    const canApprove = $derived(!busy && !expired && proposal?.status === 'pending' && proposal?.review_nonce
        && proposal.changes.every((/** @type {{field: string}} */ item) => acknowledged.includes(item.field)));

    /** @param {string} id */
    async function load(id) {
        loadedId = id;
        proposal = null;
        acknowledged = [];
        error = '';
        if (!/^adm_[a-f0-9]{32}$/.test(id)) {
            error = 'Open the review link supplied with an administrative proposal.';
            return;
        }
        busy = true;
        try {
            const current = await apiJson(root + id);
            const reviewed = current.status === 'pending' ? await apiJson(root + id + '/review') : current;
            if (loadedId === id) proposal = reviewed;
        } catch (problem) {
            if (loadedId === id) error = problem instanceof Error ? problem.message : 'The proposal could not be loaded.';
        } finally {
            if (loadedId === id) busy = false;
        }
    }

    afterNavigate(() => {
        const id = $page.url.searchParams.get('change') || '';
        if (id !== loadedId || !proposal) load(id);
    });
    onMount(() => {
        const timer = setInterval(() => { now = Date.now() / 1000; }, 1000);
        return () => clearInterval(timer);
    });

    /** @param {boolean} approval */
    async function decide(approval) {
        if (approval && !canApprove) return;
        busy = true;
        error = '';
        try {
            const result = await apiJson(root + proposal.id + (approval ? '/approve' : '/reject'), {
                method: 'POST',
                body: JSON.stringify(approval ? {
                    digest: proposal.digest,
                    acknowledged_fields: acknowledged,
                    review_nonce: proposal.review_nonce
                } : {})
            });
            proposal = result;
            acknowledged = [];
        } catch (problem) {
            error = problem instanceof Error ? problem.message : 'No successful change is confirmed. Reload the proposal to check its status.';
            // A failed request must not be blindly repeated with an old review.
            proposal = { ...proposal, review_nonce: null };
        } finally {
            busy = false;
        }
    }

    /** @param {unknown} value */
    function display(value) {
        return typeof value === 'string' ? value || '(empty)' : JSON.stringify(value, null, 2);
    }
</script>

<svelte:head><title>Review administrative changes · LAMB</title></svelte:head>

<main class="review">
    <h1>Review administrative changes</h1>
    <p>Check the organization and every changed option before approving. Preparing a proposal does not apply it.</p>
    {#if error}<div class="notice error" role="alert">{error}</div>{/if}
    {#if busy && !proposal}<p role="status">Loading the current proposal…</p>{/if}
    {#if proposal}
        <section class="scope" aria-label="Administrative scope">
            <h2>{proposal.organization.name}</h2>
            <p>{proposal.organization.slug} · {proposal.mode} · {proposal.section}</p>
            <p><strong>Status:</strong> {expired ? 'expired' : proposal.status}</p>
            {#if proposal.status === 'pending'}
                <p>Review expires: {new Date((proposal.review_expires_at || proposal.expires_at) * 1000).toLocaleString()}</p>
            {/if}
            {#if proposal.organization.is_system}
                <p>This changes the system organization's settings. Other organizations are unaffected.</p>
            {/if}
        </section>
        {#if proposal.status === 'applied'}
            <div class="notice" role="status">The reviewed changes were applied. This receipt lists the exact values that were approved.</div>
        {:else if proposal.status === 'rejected'}
            <div class="notice" role="status">The proposal was rejected. No settings were changed by this proposal.</div>
        {:else if expired || proposal.status !== 'pending'}
            <div class="notice" role="status">This review can no longer be approved. Prepare a new proposal using the current settings.</div>
        {/if}
        <p><strong>Effect:</strong> {proposal.impact}</p>
        {#each proposal.changes as change (change.field)}
            <section class="change">
                <h3>{change.label}</h3>
                <div class="comparison">
                    <div><h4>Before</h4><pre>{display(change.before)}</pre></div>
                    <div><h4>After</h4><pre>{display(change.after)}</pre></div>
                </div>
                {#if proposal.status === 'pending' && !expired}
                    <label class="acknowledge">
                        <input type="checkbox" bind:group={acknowledged} value={change.field} disabled={busy} />
                        I approve this change to {change.label.toLowerCase()}.
                    </label>
                {/if}
            </section>
        {/each}
        <div class="actions">
            {#if proposal.status === 'pending' && !expired}
                <button class="primary" disabled={!canApprove} onclick={() => decide(true)}>
                    {busy ? 'Checking and applying…' : `Approve ${proposal.changes.length} ${proposal.changes.length === 1 ? 'change' : 'changes'}`}
                </button>
                <button disabled={busy} onclick={() => decide(false)}>Reject proposal</button>
            {/if}
            <button disabled={busy} onclick={() => load(loadedId)}>Reload current status</button>
            <a href={`${base}/org-admin?org=${encodeURIComponent(proposal.organization.slug)}&view=settings`}>Organization settings</a>
        </div>
        <p class="reference">Proposal {proposal.id}</p>
    {:else if !busy}
        <button onclick={() => load($page.url.searchParams.get('change') || '')}>Retry loading</button>
    {/if}
</main>

<style>
    .review { max-width: 62rem; margin: 2rem auto; padding: 1.5rem; color: #203449; }
    h1 { font-size: 1.8rem; font-weight: 700; margin-bottom: .75rem; }
    h2 { font-size: 1.3rem; font-weight: 700; }
    h3 { font-weight: 700; font-size: 1.1rem; }
    h4 { font-weight: 600; margin-bottom: .4rem; }
    p { margin: .6rem 0; }
    .scope, .change { border: 1px solid #c9d5df; border-radius: .5rem; padding: 1.25rem; margin: 1rem 0; background: white; }
    .comparison { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1rem; margin: 1rem 0; }
    pre { white-space: pre-wrap; overflow-wrap: anywhere; padding: .8rem; background: #f0f4f7; border-radius: .25rem; font-size: .95rem; }
    .acknowledge { display: flex; align-items: flex-start; gap: .75rem; padding: .5rem 0; }
    input { margin-top: .2rem; width: 1.1rem; height: 1.1rem; flex-shrink: 0; }
    .actions { display: flex; flex-wrap: wrap; align-items: center; gap: .75rem; }
    button { border: 1px solid #8a9eaf; border-radius: .35rem; padding: .7rem 1rem; background: white; font-weight: 600; }
    button.primary { color: white; background: #1765a6; border-color: #1765a6; }
    button:disabled { opacity: .5; cursor: not-allowed; }
    :focus-visible { outline: 3px solid #2271b3; outline-offset: 3px; }
    a { color: #155e9b; text-decoration: underline; }
    .notice { padding: 1rem; background: #e8f2f7; border-left: 4px solid #2271b3; margin: 1rem 0; }
    .error { background: #fff0ef; border-color: #b02d30; }
    .reference { font-size: .85rem; overflow-wrap: anywhere; }
    @media (max-width: 600px) { .review { margin: 0 auto; padding: 1rem; } .comparison { grid-template-columns: 1fr; } }
</style>
