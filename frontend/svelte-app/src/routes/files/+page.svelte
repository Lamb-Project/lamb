<script lang="ts">
    import { _ , locale } from 'svelte-i18n';
    import { onDestroy } from 'svelte';
    import { user } from '$lib/stores/userStore';
    import {
        listFiles, readFile, removeFile, saveDownload, FileRequestError, type PersonalFile
    } from '$lib/services/personalFiles';

    let files = $state<PersonalFile[]>([]);
    let query = $state('');
    let filter = $state('');
    let loading = $state(true);
    let busy = $state(false);
    let error = $state('');
    let notice = $state('');
    let refresh = $state(0);
    let active = $state<PersonalFile | null>(null);
    let dialog: HTMLDialogElement;
    let deleting = $state(false);
    let image = $state('');
    let text = $state('');
    let truncated = $state(false);
    let operation: AbortController | undefined;
    let visible = $derived(files.filter(file =>
        (!filter || file.kind === filter) && file.name.normalize().toLowerCase().includes(query.normalize().trim().toLowerCase())));
    let date = $derived(new Intl.DateTimeFormat($locale || 'en', {dateStyle:'medium', timeStyle:'short'}));
    let bytes = $derived(new Intl.NumberFormat($locale || 'en', {style:'unit', unit:'byte', notation:'compact'}));

    function resetDetail() {
        operation?.abort();
        operation = undefined;
        if (image) URL.revokeObjectURL(image);
        active = null;
        text = image = '';
        truncated = deleting = busy = false;
    }

    $effect(() => {
        const token = $user.token;
        const controller = new AbortController();
        // Both account switches and explicit refreshes invalidate the old list.
        refresh;
        files = [];
        loading = true;
        if (token) listFiles(token, controller.signal)
            .then(rows => { if (!controller.signal.aborted) files = rows; })
            .catch(() => { if (!controller.signal.aborted) error = 'loadFailed'; })
            .finally(() => { if (!controller.signal.aborted) loading = false; });
        return () => {
            controller.abort();
            dialog?.close();
            resetDetail();
        };
    });
    onDestroy(resetDetail);

    function failure(reason: unknown) {
        const status = reason instanceof FileRequestError ? reason.status : 0;
        error = status === 409 ? 'inUse' : status === 404 || status === 412 ? 'changed' : 'failed';
        dialog.close();
        if (status === 404 || status === 409 || status === 412) refresh++;
    }

    async function read(file: PersonalFile, preview: boolean) {
        const token = $user.token;
        if (!token || busy) return;
        error = notice = '';
        const controller = operation = new AbortController();
        busy = true;
        if (preview) {
            active = file;
            dialog.showModal();
        }
        try {
            const response = await readFile(file, preview, token, controller.signal);
            const data = await response.blob();
            if (controller.signal.aborted || token !== $user.token) return;
            if (!preview) saveDownload(data, file.name);
            else if (file.kind === 'image') image = URL.createObjectURL(data);
            else {
                const content = await data.text();
                if (controller.signal.aborted) return;
                text = content;
                truncated = response.headers.get('X-Preview-Truncated') === 'true';
            }
        } catch (reason) {
            if (!controller.signal.aborted) failure(reason);
        } finally {
            if (operation === controller) busy = false;
        }
    }

    function confirmRemoval(file: PersonalFile) {
        if (busy || file.in_use) return;
        notice = error = '';
        active = file;
        deleting = true;
        dialog.showModal();
    }

    async function remove() {
        const file = active;
        const token = $user.token;
        if (!deleting || !token || !file || file.in_use || busy) return;
        const controller = operation = new AbortController();
        busy = true;
        try {
            await removeFile(file, token, controller.signal);
            if (controller.signal.aborted || token !== $user.token) return;
            files = files.filter(item => item.path !== file.path);
            notice = 'deleted';
            dialog.close();
        } catch (reason) {
            if (!controller.signal.aborted) failure(reason);
        } finally {
            if (operation === controller) busy = false;
        }
    }
</script>

<svelte:head><title>{$_('personalFiles.title')} · LAMB</title></svelte:head>
<main class="max-w-6xl mx-auto px-4 py-8">
    <div class="flex items-center justify-between gap-3">
        <h1 class="text-2xl font-bold text-gray-900">{$_('personalFiles.title')}</h1>
        <button class="border rounded px-3 py-2 text-sm text-brand" disabled={busy || loading}
            onclick={() => { notice = error = ''; refresh++; }}>{$_('personalFiles.refresh')}</button>
    </div>
    <p class="mt-2 text-gray-600">{$_('personalFiles.intro')}</p>
    {#if error}<p role="alert" class="mt-4 rounded-lg bg-red-50 text-red-800 p-3">{$_('personalFiles.'+error)}</p>{/if}
    {#if notice}<p role="status" class="mt-4 rounded-lg bg-green-50 text-green-900 p-3">{$_('personalFiles.'+notice)}</p>{/if}
    <div class="flex flex-col sm:flex-row gap-3 my-5">
        <input type="search" bind:value={query} class="min-w-0 flex-1 border rounded p-2" aria-label={$_('personalFiles.search')}
            placeholder={$_('personalFiles.search')} />
        <select bind:value={filter} class="border rounded p-2" aria-label={$_('personalFiles.kind')}>
            <option value="">{$_('personalFiles.all')}</option>
            <option value="document">{$_('personalFiles.documents')}</option>
            <option value="image">{$_('personalFiles.images')}</option>
        </select>
    </div>
    {#if loading}
        <p role="status">{$_('personalFiles.loading')}</p>
    {:else if !visible.length && error !== 'loadFailed'}
        <p class="p-8 text-center text-gray-600 bg-gray-50 rounded">{$_(files.length ? 'personalFiles.noResults' : 'personalFiles.empty')}</p>
    {:else}
        <ul class="divide-y border rounded-lg bg-white">
            {#each visible as file (file.path)}
                <li class="flex flex-col sm:flex-row gap-3 sm:items-center justify-between p-4">
                    <div class="min-w-0">
                        <div class="font-medium text-gray-900 break-all">{file.name}</div>
                        <div class="text-sm text-gray-600 break-all">{file.path} · {bytes.format(file.size)} · {date.format(file.modified*1000)}</div>
                        {#if file.in_use}<div class="text-sm text-amber-900 mt-1">{$_('personalFiles.inUse')}</div>{/if}
                    </div>
                    <div class="flex flex-wrap gap-2 shrink-0">
                        <button class="text-sm text-brand border rounded px-3 py-2" disabled={busy}
                            onclick={() => read(file,true)}>{$_('personalFiles.view')}</button>
                        <button class="text-sm text-brand border rounded px-3 py-2" disabled={busy}
                            onclick={() => read(file,false)}>{$_('personalFiles.download')}</button>
                        <button class="text-sm text-red-700 border rounded px-3 py-2 disabled:opacity-50" disabled={busy || file.in_use}
                            onclick={() => confirmRemoval(file)}>{$_('personalFiles.remove')}</button>
                    </div>
                </li>
            {/each}
        </ul>
    {/if}
</main>

<dialog bind:this={dialog} onclose={resetDetail} oncancel={event => { if (deleting && busy) event.preventDefault(); }}
    aria-labelledby="file-title" class="m-auto w-11/12 max-w-3xl rounded-xl p-5 shadow-lg backdrop:bg-black/40">
    <h2 class="font-semibold text-lg break-all" id="file-title">{active?.name}</h2>
    {#if deleting}
        <p class="my-4">{$_('personalFiles.confirm')}</p>
    {:else if busy}
        <p class="my-4" role="status">{$_('personalFiles.loading')}</p>
    {:else if image}
        <img src={image} alt={active?.name} class="max-h-[65vh] mx-auto my-4 object-contain" />
    {:else}
        <pre class="mt-4 text-sm bg-gray-50 rounded p-4 max-h-[60vh] overflow-auto whitespace-pre-wrap break-words">{text}</pre>
        {#if truncated}<p class="mt-2 text-sm text-gray-600">{$_('personalFiles.truncated')}</p>{/if}
    {/if}
    <div class="flex justify-end gap-3 mt-5">
        <button class="border rounded px-4 py-2" disabled={deleting && busy} onclick={() => dialog.close()}>
            {$_(deleting ? 'personalFiles.cancel' : 'personalFiles.close')}
        </button>
        {#if deleting}
            <button disabled={busy} class="bg-red-700 text-white rounded px-4 py-2" onclick={remove}>{$_('personalFiles.remove')}</button>
        {/if}
    </div>
</dialog>
