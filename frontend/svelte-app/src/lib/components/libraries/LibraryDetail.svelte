<!--
  @component LibraryDetail
  Shows library metadata, item list, file upload, and import actions.
  Receives libraryId as a prop from the page.
-->
<script>
    import { teamMember, workspace } from '$lib/session/team';
    import { onMount, onDestroy } from 'svelte';
    import {
        getLibrary, getItems, uploadFile, deleteItem,
        getItemStatus, exportLibrary, toggleSharing,
    } from '$lib/services/libraryService';
    import { _ } from '$lib/i18n';
    import LibraryCleanup from './LibraryCleanup.svelte';
    import { user } from '$lib/stores/userStore';
    import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';
    import { focusAfterRefresh } from '$lib/components/modals/modalFocus.js';
    import ImportModal from '$lib/components/modals/ImportModal.svelte';
    import LibraryItemDetails from './LibraryItemDetails.svelte';
    import { usedBy } from './usedBy.svelte.js';
    import { pluginForFile } from '$lib/utils/importPlugin.js';

    let { libraryId = '' } = $props();
    const uses = usedBy();
    let expandedItem = $state('');

    // Library data
    /** @type {import('$lib/services/libraryService').Library | null} */
    let library = $state(null);
    /** @type {import('$lib/services/libraryService').LibraryItem[]} */
    let items = $state([]);
    let totalItems = $state(0);
    let loading = $state(true);
    let error = $state('');
    let successMessage = $state('');
    /** @type {Array<{name: string, receipt?: number}>} */
    let cleanups = $state([]);

    // Upload state
    /** @type {File|null} */
    /** @type {HTMLInputElement | undefined} */
    let fileControl = $state();
    /** @type {File | null} */
    let selectedFile = $state(null);
    let fileTitle = $state('');
    let uploading = $state(false);

    // Polling
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let pollTimer;
    let refreshFailed = $state(false);
    let pollFailures = 0;

    // Delete item modal
    let showDeleteItemModal = $state(false);
    let isDeletingItem = $state(false);
    let deleteItemTarget = $state({ id: '', title: '' });

    // Import modal ref
    /** @type {{ open: (libraryId: string, trigger?: HTMLElement) => Promise<void> }} */
    let importModal;
    /** @type {HTMLButtonElement|undefined} */
    let primaryButton = $state();
    /** @type {HTMLElement|null} */
    let deleteTrigger = $state(null);

    let isOwner = $derived.by(() => !workspace?.support && !!library?.is_owner);

    // --- Resilience plumbing (#352, M4-M7) ---
    // - isMounted prevents setState writes after the user navigates away
    // - currentLoadId tags every loadData() invocation so a stale fetch that
    //   resolves AFTER a newer one cannot overwrite current state
    // - successTimer is tracked so we can clear it on unmount
    let isMounted = true;
    let currentLoadId = 0;
    /** @type {ReturnType<typeof setTimeout>|null} */
    let successTimer = null;

    // The route keys this component by libraryId. A new library gets its
    // own file selection, upload state and timer.
    onMount(() => { void loadData(); });
    onDestroy(() => {
        isMounted = false;
        clearTimeout(pollTimer);
        if (successTimer) clearTimeout(successTimer);
    });

    async function loadData() {
        // Tag this run; if a newer call starts before we finish, our writes
        // are dropped on resolution to prevent stale data from clobbering
        // the current view (#352, M4).
        const myLoadId = ++currentLoadId;

        clearTimeout(pollTimer);
        refreshFailed = false;
        loading = true;
        error = '';
        try {
            const [lib, itemsData] = await Promise.all([
                getLibrary(libraryId),
                getItems(libraryId, { limit: 100 }),
            ]);
            if (!isMounted || myLoadId !== currentLoadId) return;
            library = lib;
            items = itemsData.items || [];
            totalItems = itemsData.total || items.length;
            pollFailures = 0;
            scheduleStatusCheck(myLoadId);
        } catch (/** @type {unknown} */ err) {
            if (!isMounted || myLoadId !== currentLoadId) return;
            // Session-expired errors are already redirecting elsewhere.
            if (err instanceof Error && err.message.startsWith('Session expired')) return;
            refreshFailed = true;
            // Prefer the server's reason, e.g. when the Library is unavailable (503) (#350).
            const detail = /** @type {any} */ (err)?.response?.data?.detail;
            error = typeof detail === 'string' ? detail : err instanceof Error ? err.message : 'Failed to load library';
        } finally {
            if (isMounted && myLoadId === currentLoadId) loading = false;
        }
    }

    // Schedule after each completed pass so slow requests cannot overlap.
    /** @param {number} load */
    function scheduleStatusCheck(load) {
        if (!isMounted || currentLoadId !== load || !items.some(pending)) return;
        pollTimer = setTimeout(() => { void pollPendingItems(load); }, 3000);
    }

    /** @param {import('$lib/services/libraryService').LibraryItem} item */
    function pending(item) {
        return item.status === 'processing' || item.status === 'pending';
    }

    /** @param {number} load */
    async function pollPendingItems(load) {
        if (!isMounted || load !== currentLoadId) return;
        let sawError = false;
        for (const item of items.filter(pending)) {
            try {
                const result = await getItemStatus(libraryId, item.id);
                if (!isMounted || load !== currentLoadId) return;
                if (result?.item_id && result.item_id !== item.id) throw new Error('Unexpected item');
                if (!['pending', 'processing', 'ready', 'failed'].includes(result?.status)) {
                    throw new Error('Unexpected status');
                }
                item.status = result.status;
                item.problem = result.problem;
            } catch (e) {
                if (!isMounted || load !== currentLoadId) return;
                if (e instanceof Error && e.message.startsWith('Session expired')) return;
                sawError = true;
            }
        }
        pollFailures = sawError ? pollFailures + 1 : 0;
        if (pollFailures >= 5) {
            error = $_('libraries.statusInterrupted');
            refreshFailed = true;
            return;
        }
        scheduleStatusCheck(load);
    }

    /** @param {string} msg */
    function showSuccess(msg) {
        successMessage = msg;
        // Clear any previous pending timer so rapid successes don't accumulate
        // and so unmount doesn't fire setState on a destroyed component (#352, M6).
        if (successTimer) clearTimeout(successTimer);
        successTimer = setTimeout(() => {
            if (isMounted) successMessage = '';
            successTimer = null;
        }, 4000);
    }

    function handleFileSelect() {
        const previous = selectedFile?.name;
        selectedFile = fileControl?.files?.[0] || null;
        if (!fileTitle || fileTitle === previous) fileTitle = selectedFile?.name || '';
        error = '';
    }

    async function handleUpload() {
        if (!selectedFile || uploading) return;
        const MAX_FILE_SIZE = 500 * 1024 * 1024;
        if (selectedFile.size > MAX_FILE_SIZE) {
            error = $_('libraries.fileTooLarge', { default: 'File exceeds 500 MB limit.' });
            return;
        }
        uploading = true;
        successMessage = '';
        error = '';
        try {
            const result = await uploadFile(libraryId, selectedFile, {
                title: fileTitle.trim() || selectedFile.name,
                pluginName: pluginForFile(selectedFile),
            });
            if (!isMounted) return;
            selectedFile = null;
            if (fileControl) fileControl.value = '';
            fileTitle = '';
            showSuccess(result?.already_present
                ? $_('libraries.uploadPresent', { default: 'This file was already in the library as “{title}”.', values: { title: result.title || '' } })
                : $_('libraries.uploadSuccess', { default: 'File uploaded. Processing...' }));
            await loadData();
        } catch (/** @type {unknown} */ err) {
            if (!isMounted) return;
            error = err instanceof Error ? err.message : 'Upload failed';
        } finally {
            if (isMounted) uploading = false;
        }
    }

    // Import callback
    async function handleImported() {
        showSuccess($_('libraries.importSuccess', { default: 'Import started.' }));
        await loadData();
        await focusAfterRefresh(() => primaryButton);
    }

    // Delete item
    /** @param {any} item @param {HTMLElement} trigger */
    function requestDeleteItem(item, trigger) {
        deleteTrigger = trigger;
        deleteItemTarget = { id: item.id, title: item.title };
        void uses.check(libraryId, item.id);
        showDeleteItemModal = true;
    }

    async function handleDeleteItemConfirm() {
        isDeletingItem = true;
        try {
            const result = await deleteItem(libraryId, deleteItemTarget.id);
            if (!isMounted) return;
            showDeleteItemModal = false;
            if (result?.cleanup_status === 'pending') {
                cleanups.push({ name: deleteItemTarget.title, receipt: result.cleanup_receipt });
            } else {
                showSuccess($_('libraries.itemDeleteSuccess', { default: 'Item deleted.' }));
            }
            await loadData();
            await focusAfterRefresh(() => primaryButton);
        } catch (/** @type {unknown} */ err) {
            if (isMounted) error = err instanceof Error ? err.message : 'Delete failed';
        } finally {
            if (isMounted) isDeletingItem = false;
        }
    }

    // Export
    async function handleExport() {
        try {
            await exportLibrary(libraryId, `${library?.name || 'library'}.zip`);
        } catch (/** @type {unknown} */ err) {
            if (isMounted) error = err instanceof Error ? err.message : 'Export failed';
        }
    }

    // Sharing
    async function handleToggleSharing() {
        if (!library) return;
        try {
            await toggleSharing(libraryId, !library.is_shared);
            if (!isMounted) return;
            library.is_shared = !library.is_shared;
            library = { ...library };
            showSuccess(library.is_shared
                ? $_('libraries.shareSuccess', { default: 'Library shared.' })
                : $_('libraries.unshareSuccess', { default: 'Library is now private.' }));
        } catch (/** @type {unknown} */ err) {
            if (isMounted) error = err instanceof Error ? err.message : 'Failed to toggle sharing';
        }
    }

    function formatDate(ts) {
        if (!ts) return '';
        const d = typeof ts === 'number' ? new Date(ts * 1000) : new Date(ts);
        return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
    }

    function formatSize(bytes) {
        if (!bytes) return '';
        if (bytes < 1024) return `${bytes} B`;
        if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
        return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
    }

    function statusBadge(status) {
        switch (status) {
            case 'ready': return 'bg-green-100 text-green-800';
            case 'processing': case 'pending': return 'bg-yellow-100 text-yellow-800';
            case 'failed': return 'bg-red-100 text-red-800';
            default: return 'bg-gray-100 text-gray-800';
        }
    }
</script>

{#if loading}
    <div class="p-6 text-center">
        <div class="animate-pulse text-gray-500">{$_('libraries.loading', { default: 'Loading...' })}</div>
    </div>
{:else if error && !library}
    <div class="p-6 text-center" role="alert">
        <p class="text-red-500">{error}</p>
        <button type="button" class="underline" onclick={loadData}>{$_('knowledgeBases.list.retry')}</button>
    </div>
{:else if library}
    <div class="space-y-6">
        <span hidden data-aac-resource="library" data-aac-id={libraryId} data-aac-tab="files"></span>
        <!-- Success banner -->
        {#each cleanups as entry (entry)}
            <LibraryCleanup {...entry} dismiss={() => { cleanups = cleanups.filter(row => row !== entry); }} />
        {/each}
        {#if successMessage}
            <div class="p-3 bg-green-50 border border-green-200 rounded-md text-sm text-green-700" role="status">{successMessage}</div>
        {/if}
        {#if error}
            <div class="p-3 bg-red-50 border border-red-200 rounded-md text-sm text-red-700" role="alert">
                {error}
                {#if refreshFailed}
                    <button type="button" class="ml-2 underline" onclick={loadData}>{$_('knowledgeBases.list.retry')}</button>
                {/if}
            </div>
        {/if}

        <!-- Metadata card -->
        <div class="bg-white shadow rounded-lg p-6">
            <div class="flex items-start justify-between">
                <div>
                    <h2 class="text-xl font-semibold text-gray-900">{library.name}</h2>
                    {#if library.description}
                        <p class="mt-1 text-sm text-gray-500">{library.description}</p>
                    {/if}
                </div>
                <div class="flex gap-2">
                    {#if isOwner}
                        {#if !teamMember}<button
                            type="button"
                            onclick={handleToggleSharing}
                            class="text-xs px-3 py-1.5 rounded border {library.is_shared ? 'border-green-300 text-green-700 bg-green-50 hover:bg-green-100' : 'border-gray-300 text-gray-600 bg-gray-50 hover:bg-gray-100'}"
                        >
                            {library.is_shared
                                ? $_('libraries.sharing.shared', { default: 'Shared' })
                                : $_('libraries.sharing.private', { default: 'Private' })}
                        </button>{/if}
                    {/if}
                    <button
                        type="button"
                        onclick={handleExport}
                        class="text-xs px-3 py-1.5 rounded border border-gray-300 text-gray-600 bg-gray-50 hover:bg-gray-100"
                    >
                        {$_('libraries.export', { default: 'Export' })}
                    </button>
                </div>
            </div>
            <dl class="mt-4 grid grid-cols-2 sm:grid-cols-4 gap-4 text-sm">
                <div>
                    <dt class="text-gray-500">{$_('libraries.items.title', { default: 'Items' })}</dt>
                    <dd class="font-medium text-gray-900">{totalItems}</dd>
                </div>
                <div>
                    <dt class="text-gray-500">{$_('libraries.owner', { default: 'Owner' })}</dt>
                    <dd class="font-medium text-gray-900">{library.owner_name || library.owner_email || '-'}</dd>
                </div>
                <div>
                    <dt class="text-gray-500">{$_('libraries.createdAt', { default: 'Created' })}</dt>
                    <dd class="font-medium text-gray-900">{formatDate(library.created_at)}</dd>
                </div>
                <div>
                    <dt class="text-gray-500">ID</dt>
                    <dd class="font-mono text-xs text-gray-500 truncate" title={library.id}>{library.id}</dd>
                </div>
            </dl>
        </div>

        {#if !workspace?.support && (isOwner || library.is_shared)}
            <div class="bg-white shadow rounded-lg p-6">
                <h3 class="text-base font-semibold text-gray-900 mb-4">
                    {$_('libraries.addContent', { default: 'Add Content' })}
                </h3>
                <div class="flex flex-wrap items-end gap-4">
                    <div class="flex-1 min-w-[200px]">
                        <label for="upload-file" class="block text-sm font-medium text-gray-700 mb-1">
                            {$_('libraries.uploadFile', { default: 'Upload file' })}
                        </label>
                        <input
                            id="upload-file"
                            bind:this={fileControl}
                            type="file"
                            onchange={handleFileSelect}
                            class="block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-md file:border-0 file:text-sm file:font-semibold file:bg-[#2271b3] file:text-white hover:file:bg-[#195a91]"
                            disabled={uploading}
                        />
                    </div>
                    <div class="w-48">
                        <label for="upload-title" class="block text-sm font-medium text-gray-700 mb-1">
                            {$_('libraries.titleOptional', { default: 'Title' })}
                        </label>
                        <input
                            id="upload-title"
                            type="text"
                            bind:value={fileTitle}
                            maxlength="200"
                            class="block w-full border border-gray-300 rounded-md shadow-sm px-3 py-2 text-sm focus:ring-[#2271b3] focus:border-[#2271b3]"
                            disabled={uploading}
                        />
                    </div>
                    <button
                        type="button"
                        onclick={handleUpload}
                        disabled={!selectedFile || uploading}
                        class="px-4 py-2 text-sm font-medium text-white rounded-md shadow-sm bg-[#2271b3] hover:bg-[#195a91] disabled:opacity-50"
                    >
                        {uploading
                            ? $_('libraries.uploading', { default: 'Uploading...' })
                            : $_('libraries.upload', { default: 'Upload' })}
                    </button>
                    <button
                        type="button"
                        bind:this={primaryButton}
                        onclick={(event) => importModal.open(libraryId, event.currentTarget)}
                        class="px-4 py-2 text-sm font-medium text-gray-700 border border-gray-300 rounded-md hover:bg-gray-50"
                    >
                        {$_('libraries.importContent', { default: 'Import URL / YouTube' })}
                    </button>
                </div>
            </div>
        {/if}

        <div class="bg-white shadow rounded-lg overflow-hidden">
            <div class="px-6 py-4 border-b border-gray-200">
                <h3 class="text-base font-semibold text-gray-900">
                    {$_('libraries.items.title', { default: 'Items' })}
                    <span class="ml-1 text-sm font-normal text-gray-500">({totalItems})</span>
                </h3>
            </div>

            {#if items.length === 0}
                <div class="p-6 text-center text-gray-500">
                    {$_('libraries.items.empty', { default: 'No items yet. Upload a file or import content to get started.' })}
                </div>
            {:else}
                <div class="@container overflow-x-auto">
                    <table class="min-w-full divide-y divide-gray-200">
                        <thead class="bg-gray-50">
                            <tr>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">{$_('libraries.items.titleCol', { default: 'Title' })}</th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">{$_('libraries.items.source', { default: 'Source' })}</th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">{$_('libraries.items.size', { default: 'Size' })}</th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">{$_('libraries.items.status', { default: 'Status' })}</th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">{$_('libraries.items.created', { default: 'Created' })}</th>
                                {#if isOwner}
                                    <th class="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase">{$_('libraries.actions', { default: 'Actions' })}</th>
                                {/if}
                            </tr>
                        </thead>
                        <tbody class="bg-white divide-y divide-gray-200">
                            {#each items as item (item.id)}
                                <tr class="hover:bg-gray-50">
                                    <td class="px-4 py-3">
                                        {#if item.status === 'ready'}
                                            <button type="button" class="text-left text-sm font-medium text-brand underline"
                                                aria-expanded={expandedItem === item.id}
                                                onclick={() => expandedItem = expandedItem === item.id ? '' : item.id}>
                                                {item.title || item.original_filename || $_('libraryDocument.title')}
                                            </button>
                                        {:else}
                                            <div class="text-sm font-medium text-gray-900">{item.title}</div>
                                        {/if}
                                        {#if item.original_filename}
                                            <div class="text-xs text-gray-400">{item.original_filename}</div>
                                        {/if}
                                    </td>
                                    <td class="px-4 py-3 text-sm text-gray-500">{item.source_type}</td>
                                    <td class="px-4 py-3 text-sm text-gray-500">{formatSize(item.file_size)}</td>
                                    <td class="px-4 py-3">
                                        <span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium {statusBadge(item.status)}">
                                            {item.status}
                                        </span>
                                        {#if item.status === 'failed' && item.problem}
                                            <p class="mt-1 text-xs text-red-700">{$_('libraries.problem.' + item.problem, { default: $_('libraries.problem.other') })}</p>
                                        {/if}
                                    </td>
                                    <td class="px-4 py-3 text-sm text-gray-500">{formatDate(item.created_at)}</td>
                                    {#if isOwner}
                                        <td class="px-4 py-3 text-right">
                                            <button
                                                type="button"
                                                onclick={(event) => requestDeleteItem(item, event.currentTarget)}
                                                class="text-sm text-red-600 hover:text-red-900"
                                            >
                                                {$_('libraries.delete', { default: 'Delete' })}
                                            </button>
                                        </td>
                                    {/if}
                                </tr>
                                {#if item.status === 'ready' && expandedItem === item.id}
                                    <tr>
                                        <td colspan={isOwner ? 6 : 5}>
                                            <!-- As wide as what is visible, also when the table scrolls sideways. -->
                                            <div class="sticky left-0 w-[100cqw]">
                                                <LibraryItemDetails {libraryId} itemId={item.id} organizationId={library.organization_id}
                                                    canEdit={isOwner} onsaved={(title) => { item.title = title; }} />
                                            </div>
                                        </td>
                                    </tr>
                                {/if}
                            {/each}
                        </tbody>
                    </table>
                </div>
            {/if}
        </div>
    </div>
{/if}

<ImportModal bind:this={importModal} on:imported={handleImported} />

<ConfirmationModal
    returnFocus={deleteTrigger}
    bind:isOpen={showDeleteItemModal}
    bind:isLoading={isDeletingItem}
    title={$_('libraries.deleteItemModal.title', { default: 'Delete Item' })}
    message={`${$_('libraries.deleteItemModal.message', { values: { title: deleteItemTarget.title } })} ${uses.text($_)}`}
    confirmText={$_('libraries.deleteItemModal.confirm', { default: 'Delete' })}
    variant="danger"
    onconfirm={handleDeleteItemConfirm}
    oncancel={() => { showDeleteItemModal = false; }}
/>
