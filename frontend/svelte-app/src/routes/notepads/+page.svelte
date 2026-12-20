<script lang="ts">
    import { beforeNavigate } from '$app/navigation';
    import { onDestroy } from 'svelte';
    import { _ } from '$lib/i18n';
    import { teamMember, workspace } from '$lib/session/team';
    import Shelf from '$lib/notepads/Shelf.svelte';
    import {
        openBook, saveBook, shareBook, deleteBook, NotepadError, problem,
        type Book, type Limits, type Summary, type Draft
    } from '$lib/notepads/service';

    let saved = $state<Book | null>(null);
    let bounds = $state<Limits | null>(null);
    let draft: Draft = $state({ name: '', pages: [] });
    let baseline = $state('');
    let index = $state(0);
    let busy = $state(false);
    let error = $state('');
    let failedOpen = $state<Summary | null>(null);
    let pending: AbortController | null = null;
    let editable = $derived(!workspace?.support && (!saved || saved.is_owner));
    let dirty = $derived(!!bounds && !!baseline && baseline !== JSON.stringify(draft));
    let current = $derived(draft.pages[index]);
    const blank = () => ({ title: '', text: '' });

    beforeNavigate(nav => {
        if (dirty && (nav.willUnload || !window.confirm($_('notepads.discard')))) nav.cancel();
    });
    onDestroy(() => pending?.abort());

    function show(book: Book | null) {
        saved = book;
        draft = book ? { name: book.name, pages: book.pages.map(p => ({ ...p })) } : { name: '', pages: [blank()] };
        baseline = JSON.stringify(draft);
        error = '';
        failedOpen = null;
        index = Math.max(0, Math.min(index, draft.pages.length - 1));
    }

    async function open(item: Summary | null, limits: Limits) {
        error = '';
        failedOpen = null;
        index = 0;
        if (!item) {
            bounds = limits;
            show(null);
            return;
        }
        pending?.abort();
        const controller = new AbortController();
        pending = controller;
        busy = true;
        try {
            const book = await openBook(item.id, controller.signal);
            if (!controller.signal.aborted) {
                bounds = limits;
                show(book);
            }
        } catch {
            if (!controller.signal.aborted) {
                error = $_('notepads.loadError');
                failedOpen = item;
                retryOpen = () => open(item, limits);
            }
        } finally {
            if (!controller.signal.aborted) busy = false;
        }
    }

    let retryOpen: () => void = () => {};

    function close() {
        if (dirty && !window.confirm($_('notepads.discard'))) return;
        bounds = null;
        baseline = '';
        saved = null;
        draft = {name:'',pages:[]};
        error = '';
        index = 0;
    }

    function move(step: number) {
        const to = index + step;
        if (to < 0 || to >= draft.pages.length) return;
        const [page] = draft.pages.splice(index, 1);
        draft.pages.splice(to, 0, page);
        index = to;
    }

    async function persist(action: 'save' | 'delete' | 'share') {
        if (busy || !editable || !bounds) return;
        if (action === 'save') {
            const issue = problem(draft);
            if (issue) {
                error = $_(issue.message, {values:{number:issue.index + 1}});
                if (issue.index >= 0) index = issue.index;
                return;
            }
        } else {
            if (dirty || !saved) return;
            const confirm = action === 'delete' ? $_('notepads.deleteConfirm',{values:{name:saved.name}})
                : saved.is_shared ? $_('notepads.withdrawConfirm') : $_('notepads.shareConfirm');
            if (!window.confirm(confirm)) return;
        }
        busy = true;
        error = '';
        try {
            if (action === 'save') show(await saveBook(draft, saved));
            else if (action === 'share' && saved) show(await shareBook(saved));
            else if (action === 'delete' && saved) {
                await deleteBook(saved);
                close();
            }
        } catch (reason) {
            const failure = reason instanceof NotepadError ? reason : null;
            if (failure?.status === 409) error = $_('notepads.conflict');
            else if (failure?.status === 403 || failure?.status === 401) error = $_('notepads.denied');
            else if (failure?.overTokens) error = $_('notepads.tooLong',{values:{tokens:bounds.max_page_tokens}});
            else if (failure?.status === 422) error = $_('notepads.badSize',{values:{total:bounds.max_total_chars}});
            else error = $_('notepads.saveError');
        } finally { busy = false; }
    }
</script>

<svelte:head><title>{$_('notepads.title')} | LAMB</title></svelte:head>
<div class="mx-auto max-w-5xl w-full px-4 py-6 space-y-4 text-gray-800" data-notepads>
    {#if !bounds}
        <h1 class="text-2xl font-semibold">{$_('notepads.title')}</h1>
        <p>{$_('notepads.intro')}</p>
        <Shelf select={open} create={workspace?.support ? undefined : limits => open(null, limits)} disabled={busy}/>
        {#if failedOpen}
            <p role="alert" class="text-red-700">{error}</p>
            <button type="button" class="border rounded px-3 py-1" onclick={() => retryOpen()}>{$_('notepads.retry')}</button>
        {:else if busy}
            <p role="status">{$_('notepads.busy')}</p>
        {/if}
    {:else}
        <button type="button" disabled={busy} class="text-brand font-medium" onclick={close} data-close-notepad>
            <span aria-hidden="true">‹</span> {$_('notepads.back')}
        </button>
        <h1 class="text-2xl font-semibold [overflow-wrap:anywhere]">{saved?.name || $_('notepads.new')}</h1>
        {#if saved}
            <p class="text-sm">{!editable ? $_('notepads.readOnly',{values:{owner:saved.owner_name}})
                : saved.is_shared ? $_('notepads.shared') : $_('notepads.private')}</p>
        {/if}
        <fieldset class="min-w-0 space-y-4" disabled={busy}>
            {#if editable}
                <label class="block font-medium">{$_('notepads.name')}
                    <input data-notepad-name class="block border rounded p-2 w-full" bind:value={draft.name} maxlength="120"/>
                </label>
                <div class="space-y-1 bg-blue-50 text-sm p-3 rounded">
                    <p>{$_('notepads.warning')}</p>
                    <p>{$_('notepads.privacy')}</p>
                    <p>{$_('notepads.limits',{values:{pages:bounds.max_pages,tokens:bounds.max_page_tokens}})}</p>
                </div>
            {/if}
            <div class="grid md:grid-cols-[minmax(12rem,1fr)_minmax(0,3fr)] gap-5">
                <div class="space-y-2 min-w-0">
                    <strong>{$_('notepads.pages',{values:{count:draft.pages.length}})}</strong>
                    <ol class="max-h-64 md:max-h-[32rem] overflow-auto divide-y">
                        {#each draft.pages as page, i}
                            <li>
                                <button type="button" class="text-left w-full rounded p-2 [overflow-wrap:anywhere] aria-current:bg-blue-100"
                                    aria-current={index === i ? 'true' : undefined} data-notepad-page={i+1}
                                    onclick={() => index = i}>{i+1}. {page.title || $_('notepads.page',{values:{number:i+1}})}</button>
                            </li>
                        {/each}
                    </ol>
                    {#if editable}
                        <button class="border rounded px-3 py-2 disabled:opacity-50" type="button" data-add-page
                            disabled={draft.pages.length >= bounds.max_pages}
                            onclick={() => { draft.pages.push(blank()); index = draft.pages.length - 1; }}>{$_('notepads.add')}</button>
                    {/if}
                </div>
                {#if current}
                    <div class="min-w-0 space-y-3">
                        <div class="flex flex-wrap gap-2 items-center text-sm">
                            <strong class="mr-auto">{$_('notepads.page',{values:{number:index+1}})}</strong>
                            {#if editable}
                                <button class="border rounded px-2 py-1 disabled:opacity-50" type="button" data-move-up
                                    disabled={!index} onclick={() => move(-1)}>{$_('notepads.up')}</button>
                                <button class="border rounded px-2 py-1 disabled:opacity-50" type="button" data-move-down
                                    disabled={index === draft.pages.length - 1} onclick={() => move(1)}>{$_('notepads.down')}</button>
                                <button type="button" data-remove-page class="px-2 py-1 text-red-700"
                                    onclick={() => { draft.pages.splice(index, 1); index = Math.max(0,Math.min(index,draft.pages.length-1)); }}>
                                    {$_('notepads.remove')}
                                </button>
                            {/if}
                        </div>
                        <label class="block">{$_('notepads.pageTitle')}
                            <input class="block w-full border rounded p-2" data-page-title maxlength="120" readonly={!editable}
                                bind:value={draft.pages[index].title}/>
                        </label>
                        <label class="block">{$_('notepads.pageText')}
                            <textarea class="block w-full border rounded p-2" rows="12" data-page-text readonly={!editable}
                                maxlength={bounds.max_page_chars} bind:value={draft.pages[index].text}></textarea>
                        </label>
                    </div>
                {:else}
                    <p>{$_('notepads.emptyBook')}</p>
                {/if}
            </div>
            {#if error}<p role="alert" class="text-red-700">{error}</p>{/if}
            {#if editable}
                <div class="flex flex-wrap gap-3 items-center border-t pt-4">
                    <button class="bg-brand text-white rounded px-4 py-2 disabled:opacity-50" data-save-notepad
                        type="button" disabled={!!saved && !dirty} onclick={() => persist('save')}>{$_('notepads.save')}</button>
                    <span class="text-gray-600 text-sm mr-auto" role="status">
                        {busy ? $_('notepads.busy') : dirty ? $_('notepads.dirty') : saved ? $_('notepads.saved',{values:{revision:saved.revision}}) : ''}
                    </span>
                    {#if saved}
                        {#if !teamMember}
                            <button type="button" data-share-notepad class="border rounded px-3 py-2 disabled:opacity-50" disabled={dirty}
                                onclick={() => persist('share')}>{saved.is_shared ? $_('notepads.withdraw') : $_('notepads.share')}</button>
                        {/if}
                        <button type="button" data-delete-notepad class="text-red-700 px-3 py-2 disabled:opacity-50" disabled={dirty}
                            onclick={() => persist('delete')}>{$_('notepads.delete')}</button>
                    {/if}
                </div>
            {/if}
        </fieldset>
    {/if}
</div>
