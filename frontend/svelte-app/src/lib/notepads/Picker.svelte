<script lang="ts">
    import { onDestroy } from 'svelte';
    import { _ } from '$lib/i18n';
    import Shelf from './Shelf.svelte';
    import { openBook, type Book, type Summary } from './service';
    import { aliasFor, insert, type Item, type Mode } from './filter';

    let { items, apply, cancel }: {
        items: Item[]; apply: (next:Item[], marker:string) => void; cancel: () => void;
    } = $props();

    let book = $state<Book | null>(null);
    let loading = $state(false);
    let error = $state('');
    let alias = $state('');
    let mode = $state<Mode>('number');
    let from = $state(1);
    let to = $state(1);
    let pending: AbortController | null = null;
    onDestroy(() => pending?.abort());

    async function select(summary: Summary) {
        pending?.abort();
        const controller = new AbortController();
        pending = controller;
        loading = true;
        error = '';
        try {
            const result = await openBook(summary.id, controller.signal);
            if (controller.signal.aborted) return;
            if (!result.pages.length) {
                error = $_('notepads.emptyBook');
                return;
            }
            book = result;
            alias = aliasFor(result, items);
            from = 1;
            to = result.page_count;
        } catch {
            if (!controller.signal.aborted) error = $_('notepads.loadError');
        } finally {
            if (!controller.signal.aborted) loading = false;
        }
    }

    function choose() {
        if (!book) return;
        const result = insert(items, {book,mode,alias,from,to});
        if (result.error) {
            error = $_(result.error);
            return;
        }
        apply(result.items, result.marker);
    }
</script>

<div class="border rounded p-3 space-y-3 min-w-0 text-sm bg-gray-50" data-notepad-picker>
    <p>{$_('notepadFilter.use')}</p>
    {#if book}
        <p class="font-semibold [overflow-wrap:anywhere]">{book.name}</p>
        <label class="block">{$_('notepadFilter.alias')}
            <input data-page-alias bind:value={alias} maxlength="64" class="block w-full border p-2 rounded"/>
        </label>
        <label class="block">{$_('notepadFilter.mode')}
            <select data-page-mode bind:value={mode} class="block w-full border p-2 rounded">
                <option value="number">{$_('notepadFilter.number')}</option>
                <option value="title">{$_('notepadFilter.title')}</option>
                <option value="random">{$_('notepadFilter.random')}</option>
            </select>
        </label>
        {#if mode !== 'random'}<p>{$_('notepadFilter.fixed')}</p>{/if}
        <label class="block">{mode === 'random' ? $_('notepadFilter.from') : $_('notepadFilter.page')}
            <select data-page-from bind:value={from} class="block w-full border p-2 rounded">
                {#each book.pages as page, index}
                    <option value={index+1}>{index+1}. {page.title}</option>
                {/each}
            </select>
        </label>
        {#if mode === 'random'}
            <label class="block">{$_('notepadFilter.to')}
                <select data-page-to bind:value={to} class="block w-full border p-2 rounded">
                    {#each book.pages as page, index}
                        <option value={index+1}>{index+1}. {page.title}</option>
                    {/each}
                </select>
            </label>
        {/if}
        <button type="button" class="bg-brand text-white rounded px-2 py-1" data-insert-notepad
            onclick={choose}>{$_('notepadFilter.insert')}</button>
        <button type="button" class="text-brand underline" onclick={() => { book = null; error = ''; }}>
            {$_('notepadFilter.other')}
        </button>
    {:else}
        <p>{$_('notepadFilter.choose')}</p>
        <Shelf {select} disabled={loading}/>
        {#if loading}<p role="status">{$_('notepads.busy')}</p>{/if}
    {/if}
    {#if error}<p role="alert" class="text-red-700">{error}</p>{/if}
    <button type="button" class="block border rounded px-2 py-1" onclick={cancel}>{$_('notepadFilter.cancel')}</button>
</div>
