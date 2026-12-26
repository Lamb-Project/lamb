<script lang="ts">
    import { _ } from '$lib/i18n';
    import DocumentCorrections from './DocumentCorrections.svelte';
    import { documentDetails, downloadDocument, type DocumentDetails } from '$lib/services/libraryDocument';

    let { organizationId, libraryId, itemId, canEdit = false, onsaved }: {
        organizationId: number; libraryId: string; itemId: string; canEdit?: boolean; onsaved?: (title: string) => void;
    } = $props();

    let attempt = $state(0);
    let result = $state<DocumentDetails | null>(null);
    let failed = $state(false);
    let downloading = $state(false);
    let downloadFailed = $state(false);
    let controller: AbortController;

    $effect(() => {
        void attempt;
        controller = new AbortController();
        const { signal } = controller;
        result = null;
        failed = downloading = downloadFailed = false;
        documentDetails(organizationId, libraryId, itemId).then(value => {
            if (!signal.aborted) result = value;
        }).catch(() => {
            if (!signal.aborted) failed = true;
        });
        return () => controller.abort();
    });

    /** Scanned pages. Only plain page numbers are shown. */
    function pagesWithoutText(metadata: unknown): number[] {
        const pages = (metadata as { pages_without_text?: unknown } | undefined)?.pages_without_text;
        return Array.isArray(pages) ? pages.filter(page => Number.isSafeInteger(page)) : [];
    }

    async function download(link: DocumentDetails['links'][number]) {
        if (downloading) return;
        const { signal } = controller;
        downloadFailed = false;
        downloading = true;
        try {
            await downloadDocument(link, signal);
        } catch {
            if (!signal.aborted) downloadFailed = true;
        } finally {
            if (!signal.aborted) downloading = false;
        }
    }
</script>

<section aria-label={$_('libraryDocument.title')} class="p-4 sm:px-6 bg-gray-50 text-sm text-gray-800">
    {#if failed}
        <p role="alert">{$_('libraryDocument.failure')}</p>
        <button type="button" class="mt-2 text-brand underline" onclick={() => attempt++}>{$_('libraryDocument.retry')}</button>
    {:else if result}
        {@const item = result.item}
        <dl class="grid gap-3 sm:grid-cols-3">
            {#if item.original_filename}
                <div><dt class="font-medium">{$_('libraryDocument.file')}</dt><dd class="break-all">{item.original_filename}</dd></div>
            {/if}
            {#if item.content_type}
                <div><dt class="font-medium">{$_('libraryDocument.type')}</dt><dd class="break-all">{item.content_type}</dd></div>
            {/if}
            <div><dt class="font-medium">{$_('libraryDocument.plugin')}</dt><dd class="break-all">{item.import_plugin}</dd></div>
            {#if item.page_count != null}
                <div><dt class="font-medium">{$_('libraryDocument.pages')}</dt><dd>{item.page_count}</dd></div>
            {/if}
            {#if item.image_count != null}
                <div><dt class="font-medium">{$_('libraryDocument.images')}</dt><dd>{item.image_count}</dd></div>
            {/if}
        </dl>
        {#if pagesWithoutText(item.metadata).length}
            <p class="mt-3">{$_('libraryDocument.pagesWithoutText', { values: { pages: pagesWithoutText(item.metadata).join(', ') } })}</p>
        {/if}
        <h4 class="mt-4 font-medium">{$_('libraryDocument.permalinks')}</h4>
        {#each result.links as link}
            <div class="mt-2 flex flex-wrap items-baseline gap-2">
                <button type="button" class="text-brand underline disabled:opacity-60"
                    onclick={() => download(link)} disabled={downloading}>
                    {link.kind === 'markdown' ? $_('libraryDocument.markdown') : $_('libraryDocument.original')}
                </button>
                <code class="min-w-0 text-xs break-all select-all">{link.path}</code>
            </div>
        {:else}
            <p>{$_('libraryDocument.none')}</p>
        {/each}
        {#if downloading}<p role="status">{$_('libraryDocument.downloading')}</p>{/if}
        {#if downloadFailed}<p class="text-red-700" role="alert">{$_('libraryDocument.downloadError')}</p>{/if}
        {#if canEdit}
            {#key itemId}<DocumentCorrections {organizationId} {libraryId} {itemId} title={item.title} {onsaved} />{/key}
        {/if}
    {:else}
        <p role="status">{$_('libraryDocument.waiting')}</p>
    {/if}
</section>
