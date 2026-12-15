<script>
    import { onDestroy } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { showSession, sidebarBusy } from '$lib/stores/aacStore.svelte';
    import { previewContinuation, confirmContinuation, getSessions } from '$lib/services/aacService';

    /** @type {{sessionId:string, previousId:string, recovery:string, draft:boolean}} */
    let {sessionId, previousId, recovery, draft} = $props();
    /** @type {import('$lib/services/aacService').ContinuationReview|null} */
    let review = $state(null);
    /** @type {HTMLDialogElement} */
    let dialog;
    let busy = $state('');
    let failure = $state('');
    /** @type {Record<string, string>} */
    const languages = {ca:'Català', es:'Español', eu:'Euskara', en:'English'};
    /** @type {AbortController|null} */
    let controller = null;
    let mounted = true;
    onDestroy(() => {
        mounted = false;
        controller?.abort();
    });

    /** @param {'preview'|'confirm'|'previous'} action */
    async function request(action) {
        if (busy || draft || $sidebarBusy) return;
        const id = sessionId;
        const selected = review;
        if (action === 'confirm' && !selected) return;
        const current = new AbortController();
        const active = () => mounted && sessionId === id && !current.signal.aborted;
        controller = current;
        busy = action;
        failure = '';
        try {
            if (action === 'previous') {
                const rows = await getSessions();
                if (!active()) return;
                const origin = rows.find(row => row.id === previousId);
                if (draft || !origin || !showSession(previousId, origin.display_title || origin.title, origin.assistant_id)) {
                    failure = 'returnFailed';
                }
            } else if (action === 'preview') {
                const next = await previewContinuation(id, current.signal);
                if (!active()) return;
                if (draft || !next?.revision || next.source_id !== id) throw new Error('Review unavailable');
                review = next;
            } else if (selected) {
                const result = await confirmContinuation(id, selected.revision, current.signal);
                if (!active()) return;
                if (draft || !result?.id || result.source_id !== id ||
                        !showSession(result.id, $_('aacSettings.freshTitle'), selected.assistant_id)) {
                    throw new Error('Could not open the conversation');
                }
                dialog.close();
            }
        } catch {
            if (!active()) return;
            review = null;
            failure = action === 'confirm' ? 'confirmFailed' : action === 'previous' ? 'returnFailed' : 'previewFailed';
        } finally {
            if (mounted && controller === current) {
                controller = null;
                busy = '';
            }
        }
    }

    function start() {
        review = null;
        dialog.showModal();
        void request('preview');
    }
    function close() {
        if (busy === 'confirm') return;
        controller?.abort();
        controller = null;
        busy = '';
        failure = '';
        review = null;
        dialog.close();
    }
</script>

<section class="my-3 rounded border border-blue-200 bg-blue-50 text-slate-900 p-3 space-y-2" data-continuation>
    {#if recovery === 'new_conversation'}
        <p>{$_('aacSettings.freshOffer')}</p>
        <button type="button" class="primary" data-review-continuation disabled={!!busy || draft || $sidebarBusy} onclick={start}>
            {$_('aacSettings.freshReview')}
        </button>
    {:else if recovery === 'shorter_answer'}
        <p>{$_('aacSettings.shorterAnswer')}</p>
    {/if}
    {#if previousId}
        <p>{$_('aacSettings.freshStart')}</p>
        <button type="button" class="outlined" data-previous-conversation disabled={!!busy || draft || $sidebarBusy}
            onclick={() => request('previous')}>{$_('aacSettings.returnOriginal')}</button>
        {#if failure === 'returnFailed'}<p role="alert">{$_('aacSettings.returnFailed')}</p>{/if}
    {/if}
    {#if draft && (previousId || recovery === 'new_conversation')}
        <p class="text-sm">{$_('aacSettings.freshDraft')}</p>
    {/if}
</section>
<dialog bind:this={dialog} aria-label={$_('aacSettings.freshReview')}
    oncancel={e => {e.preventDefault(); close();}} data-continuation-dialog>
    <div class="p-5 space-y-4">
        <h3 class="font-semibold text-lg">{$_('aacSettings.freshReview')}</h3>
        {#if busy === 'preview'}<p role="status">{$_('aacSettings.checkingSources')}</p>{/if}
        {#if failure && failure !== 'returnFailed'}<p role="alert">{$_('aacSettings.' + failure)}</p>{/if}
        {#if review}
            <p>{$_('aacSettings.freshExplanation')}</p>
            <dl class="grid gap-1">
                <dt>{$_('aacSettings.freshLanguage')}</dt>
                <dd>{languages[review.ui_language]}
                    {#if review.effective_language !== review.ui_language} → {languages[review.effective_language]}{/if}
                </dd>
                <dt>{$_('aacSettings.freshMode')}</dt>
                <dd>{$_(review.mode === 'auto' ? 'aacSettings.freshAuto' : 'aacSettings.freshGuided')}</dd>
                {#if review.assistant_id}
                    <dt>{$_('aacSettings.freshAssistant')}</dt><dd>#{review.assistant_id}</dd>
                {/if}
                {#if review.learning_scenario_id}
                    <dt>{$_('aacSettings.freshScenario')}</dt><dd>{review.learning_scenario_id} · v{review.scenario_revision}</dd>
                {/if}
                {#if review.chart_id}<dt>{$_('aacSettings.freshChart')}</dt><dd>{review.chart_id}</dd>{/if}
                <dt>{$_('aacSettings.freshSources')}</dt>
                {#each review.references as ref}
                    <dd><code>{ref.read_command}</code></dd>
                {:else}
                    <dd>{$_('aacSettings.noSources')}</dd>
                {/each}
            </dl>
            {#if review.unavailable_selections.length || review.unavailable_references}
                <p class="alert" data-continuation-unavailable>
                    {$_('aacSettings.missingSources',{values:{count:review.unavailable_references + review.unavailable_selections.length}})}
                </p>
            {/if}
            {#if review.pending_in_original}
                <p class="alert" data-continuation-pending>{$_('aacSettings.pendingInOriginal')}</p>
            {/if}
        {/if}
        <div class="flex flex-wrap gap-2 justify-end">
            <button type="button" class="outlined" disabled={busy === 'confirm'} onclick={close}
                data-dismiss-continuation>{$_('aacSettings.stayHere')}</button>
            {#if review}
                <button type="button" class="primary" data-confirm-continuation disabled={!!busy || draft || $sidebarBusy}
                    onclick={() => request('confirm')}>{$_(busy === 'confirm' ? 'aacSettings.freshOpening' : 'aacSettings.freshConfirm')}</button>
            {:else if failure}
                <button type="button" class="primary" disabled={!!busy || draft || $sidebarBusy}
                    onclick={() => request('preview')}>{$_('aacSettings.freshReview')}</button>
            {/if}
        </div>
    </div>
</dialog>

<style>
    dialog { width:min(30rem, calc(100vw - 2rem)); max-height:85dvh; margin:auto; overflow:auto;
        border:0; border-radius:.75rem; background:white; color:#0f172a; font-size:.9rem; }
    dialog::backdrop { background:rgba(15,23,42,.55); }
    dt { color:#475569; font-size:.82rem; }
    dd { margin:0 0 .4rem; overflow-wrap:anywhere; font-weight:500; }
    code { white-space:pre-wrap; font-size:.78rem; }
    button { font-weight:500; border-radius:.375rem; padding:.45rem .8rem; }
    button:disabled { opacity:.55; }
    .outlined { border:1px solid #94a3b8; color:#1e3a8a; }
    .primary { background:#1d4ed8; color:white; }
    .primary:hover:enabled { background:#1e40af; }
    .alert { padding:.65rem; background:#fffbeb; color:#78350f; border-left:3px solid #d97706; }
</style>
