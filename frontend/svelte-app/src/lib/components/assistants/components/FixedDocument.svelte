<!-- The Library document that an assistant always has (#664). -->
<script>
	import { onDestroy } from 'svelte';
	import { base } from '$app/paths';
	import { _, locale } from '$lib/i18n';
	import { getFixedDocument } from '$lib/services/assistantService';
	import { getItems, getLibraries, uploadFile } from '$lib/services/libraryService';
	import { markWorkspaceDirty } from '$lib/services/frontendManage';
	import { pluginForFile } from '$lib/utils/importPlugin.js';

	/** @typedef {{ item_id: string, title: string | null, library_id: string | null, library: string | null,
	 *   characters: number, limit: number, problem: string | null }} Found */

	let {
		value = $bindable(''),
		/** The assistant that already has this document, with the access of its owner. */
		assistantId = /** @type {number | null} */ (null),
		savedValue = '',
		found = $bindable(/** @type {Found | null} */ (null)),
		readonly = false,
		onchange = () => {}
	} = $props();

	let failed = $state(false);
	let choosing = $state(false);
	let loading = $state(false);
	let error = $state('');
	/** @type {import('$lib/services/libraryService').Library[]} */
	let libraries = $state([]);
	let library = $state('');
	/** @type {import('$lib/services/libraryService').LibraryItem[]} */
	let items = $state([]);
	let uploading = $state(false);
	/** @type {ReturnType<typeof setTimeout> | undefined} */
	let timer;
	let request = 0;
	let listing = 0;
	onDestroy(() => {
		request++;
		listing++;
		clearTimeout(timer);
	});

	const mine = $derived(libraries.find((entry) => entry.id === library)?.is_owner);

	/** @param {string} item @param {number | null} assistant */
	async function look(item, assistant) {
		const current = ++request;
		clearTimeout(timer);
		failed = false;
		try {
			const answer = await getFixedDocument(item, assistant);
			if (current !== request) return;
			found = answer;
			if (answer.problem === 'processing') timer = setTimeout(() => void look(item, assistant), 3000);
		} catch {
			if (current !== request) return;
			found = null;
			failed = true;
		}
	}

	$effect(() => {
		const item = value;
		const assistant = item && item === savedValue ? assistantId : null;
		if (item) void look(item, assistant);
		else {
			request++;
			clearTimeout(timer);
			found = null;
			failed = false;
		}
	});

	async function open() {
		choosing = true;
		loading = true;
		error = '';
		const current = ++listing;
		try {
			const all = await getLibraries();
			if (current !== listing) return;
			libraries = [...all].sort((a, b) => a.name.localeCompare(b.name));
			if (!libraries.some((entry) => entry.id === library)) library = found?.library_id || '';
			if (!libraries.some((entry) => entry.id === library)) library = libraries[0]?.id || '';
			if (library) await list();
		} catch {
			if (current === listing) error = $_('fixedDocument.loadFailed');
		} finally {
			if (current === listing) loading = false;
		}
	}

	async function list() {
		const current = ++listing;
		const wanted = library;
		loading = true;
		error = '';
		items = [];
		try {
			/** @type {typeof items} */
			let all = [];
			let page;
			do {
				page = await getItems(wanted, { limit: 100, offset: all.length });
				if (current !== listing) return;
				all = [...all, ...page.items];
			} while (page.items.length && all.length < page.total);
			items = all.filter((item) => item.status !== 'failed').sort((a, b) => a.title.localeCompare(b.title));
		} catch {
			if (current === listing) error = $_('fixedDocument.loadFailed');
		} finally {
			if (current === listing) loading = false;
		}
	}

	/** @param {string} item */
	function choose(item) {
		if (!item) return;
		value = item;
		choosing = false;
		onchange();
	}

	/** @param {Event} event */
	function remove(event) {
		value = '';
		choosing = false;
		markWorkspaceDirty(event);
		onchange();
	}

	/** @param {Event & { currentTarget: HTMLInputElement }} event */
	async function upload(event) {
		const input = event.currentTarget;
		const file = input.files?.[0];
		if (!file || uploading) return;
		const current = ++listing;
		uploading = true;
		error = '';
		try {
			const made = await uploadFile(library, file, { title: file.name, pluginName: pluginForFile(file) });
			if (current === listing) choose(made.item_id);
		} catch (reason) {
			if (current === listing) error = reason instanceof Error ? reason.message : $_('fixedDocument.uploadFailed');
		} finally {
			uploading = false;
			input.value = '';
		}
	}

	const control = 'mt-1 block w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900';
	const button = 'rounded border border-gray-300 px-3 py-1 text-sm text-gray-800 hover:bg-gray-50 disabled:opacity-50';
</script>

<section aria-labelledby="fixed-document-title" class="space-y-2" data-testid="fixed-document">
	<h4 id="fixed-document-title" class="text-sm font-medium text-gray-700">{$_('fixedDocument.title')}</h4>
	{#if !readonly}<p class="text-xs text-gray-600">{$_('fixedDocument.help')}</p>{/if}

	{#if value}
		<div class="rounded-md border border-gray-300 bg-white p-3 text-sm" aria-live="polite">
			{#if found?.title}
				<p class="break-words font-medium text-gray-900">
					{#if found.library_id && !readonly}
						<a class="text-brand underline" href="{base}/libraries?view=detail&id={found.library_id}" target="_blank" rel="noopener">{found.title}</a>
					{:else}{found.title}{/if}
				</p>
				<p class="break-words text-gray-600">{$_('fixedDocument.where', { values: { library: found.library || '' } })}</p>
			{/if}
			{#if failed}
				<p class="text-amber-900">{$_('fixedDocument.unknown')}</p>
				<button type="button" class="{button} mt-2" onclick={() => look(value, value === savedValue ? assistantId : null)}>{$_('fixedDocument.retry')}</button>
			{:else if !found}
				<p class="text-gray-600">{$_('fixedDocument.checking')}</p>
			{:else if found.problem}
				<p class={found.problem === 'processing' ? 'text-gray-700' : 'text-red-700'} data-problem={found.problem}>
					{$_(`fixedDocument.problem.${found.problem}`, { values: { limit: found.limit.toLocaleString($locale || 'en') } })}
				</p>
			{:else}
				<p class="text-gray-600">{$_('fixedDocument.size', { values: { count: found.characters.toLocaleString($locale || 'en') } })}</p>
			{/if}
		</div>
	{:else if readonly || !choosing}
		<p class="text-sm text-gray-600">{$_('fixedDocument.none')}</p>
	{/if}

	{#if !readonly}
		<div class="flex flex-wrap gap-2">
			{#if !choosing}
				<button type="button" class={button} onclick={open}>{$_(value ? 'fixedDocument.change' : 'fixedDocument.choose')}</button>
			{:else}
				<button type="button" class={button} onclick={() => { choosing = false; listing++; loading = false; }}>{$_('fixedDocument.close')}</button>
			{/if}
			{#if value}<button type="button" class={button} onclick={remove}>{$_('fixedDocument.remove')}</button>{/if}
		</div>
		{#if choosing}
			<div class="space-y-3 rounded-md border border-gray-200 bg-gray-50 p-3">
				{#if libraries.length}
					<label class="block text-sm font-medium text-gray-700">{$_('fixedDocument.library')}
						<select class={control} bind:value={library} disabled={uploading}
							onchange={(event) => { event.stopPropagation(); void list(); }}>
							{#each libraries as entry (entry.id)}<option value={entry.id}>{entry.name}</option>{/each}
						</select>
					</label>
					{#if items.length}
						<label class="block text-sm font-medium text-gray-700">{$_('fixedDocument.document')}
							<select class={control} value="" disabled={loading || uploading} onchange={(event) => choose(event.currentTarget.value)}>
								<option value="">{$_('fixedDocument.pick')}</option>
								{#each items as item (item.id)}<option value={item.id}>{item.title}</option>{/each}
							</select>
						</label>
					{:else if !loading && !error}
						<p class="text-sm text-gray-600">{$_('fixedDocument.emptyLibrary')}</p>
					{/if}
					{#if mine}
						<label class="block text-sm font-medium text-gray-700">{$_('fixedDocument.upload')}
							<input type="file" class="mt-1 block w-full text-sm" disabled={uploading} onchange={upload} />
						</label>
					{/if}
				{:else if !loading && !error}
					<p class="text-sm text-gray-600">{$_('fixedDocument.noLibraries')}
						<a class="text-brand underline" href="{base}/libraries" target="_blank" rel="noopener">{$_('libraries.title')}</a></p>
				{/if}
				{#if loading || uploading}<p class="text-sm text-gray-600" role="status">{$_(uploading ? 'libraries.uploading' : 'fixedDocument.loading')}</p>{/if}
				{#if error}<p class="text-sm text-red-700" role="alert">{error}</p>{/if}
			</div>
		{/if}
	{/if}
</section>
