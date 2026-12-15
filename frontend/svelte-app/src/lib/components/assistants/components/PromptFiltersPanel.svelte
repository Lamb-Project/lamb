<script>
	import { activeToken } from '$lib/session/team';
	import Picker from '$lib/notepads/Picker.svelte';
	import { addRandom, unlink } from '$lib/notepads/filter';
	import { _ } from '$lib/i18n';
	import { getApiUrl } from '$lib/config';
	/** @type {{definition?: any, isAdvancedMode?: boolean, systemPrompt?: string, processor?: string, onchange?: () => void}} */
	let { definition = $bindable(null), isAdvancedMode = false, systemPrompt = $bindable(''), processor = '', onchange } = $props();
	/** @type {string | null} */
	let preview = $state(null);
	let error = $state('');
	let loading = $state(false);
	/** @type {any[]} */
	let items = $derived(Array.isArray(definition?.items) ? definition.items : []);
	let active = $derived(items.filter((item) => item.enabled).length);
	let supported = $derived(!definition || (definition.version === 1 && Array.isArray(definition.items)));
	let choosing = $state(false);
	/** @type {Array<{alias:string,number:number,title:string,revision:number}>} */
	let assignments = $state([]);
	let requestId = 0;
	$effect(() => {
		systemPrompt; processor; definition;
		requestId++;
		loading = false;
		preview = null;
		assignments = [];
		error = '';
	});
	/** @param {any[]} next @param {string} marker */
	function apply(next, marker) {
		systemPrompt += (systemPrompt && !systemPrompt.endsWith('\n') ? '\n' : '') + marker;
		choosing = false;
		change(next);
	}
	/** @param {any[]} next */
	function change(next) {
		definition = { version: 1, items: next };
		preview = null;
		error = '';
		onchange?.();
	}
	function add() {
		change(addRandom(items));
	}
	/** @param {number} index @param {number} direction */
	function move(index, direction) {
		const next = [...items];
		[next[index], next[index + direction]] = [next[index + direction], next[index]];
		change(next);
	}
	async function sample() {
		const id = ++requestId;
		assignments = [];
		loading = true;
		error = '';
		preview = null;
		try {
			const response = await fetch(getApiUrl('/assistant/prompt-filters/preview'), {
				method: 'POST',
				headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${activeToken()}` },
				body: JSON.stringify({ system_prompt: systemPrompt, metadata: { prompt_processor: processor, prompt_filters: definition } })
			});
			const result = await response.json();
			if (id !== requestId) return;
			if (!response.ok || typeof result?.system_prompt !== 'string') {
				const pages = items.some(item => item.enabled && item.type === 'page');
				if (pages && response.status === 404) error = $_('notepadFilter.missing');
				else if (pages && response.status === 400) error = $_('notepadFilter.check');
				else error = response.status === 400 && typeof result?.detail === 'string'
					? result.detail : $_('assistants.form.filters.previewError');
				return;
			}
			assignments = Array.isArray(result.assigned_pages) ? result.assigned_pages : [];
			preview = result.system_prompt;
		} catch {
			if (id === requestId) error = $_('assistants.form.filters.previewError');
		} finally { if (id === requestId) loading = false; }
	}
</script>

{#if isAdvancedMode}
	<fieldset class="border p-4 rounded-md mb-4 space-y-3">
		<legend class="text-lg font-medium text-brand px-1">{$_('assistants.form.filters.title')}</legend>
		<p class="text-sm text-gray-600">{$_('assistants.form.filters.description')}</p>
		<code class="block text-sm">{'{{RANDOM:25-70}}'}</code>
		{#if !supported}
			<p role="alert" class="text-red-700">{$_('assistants.form.filters.unsupported')}</p>
		{:else}
			<ol class="space-y-2">
				{#each items as item, index (item.id)}
					<li class="border rounded p-2 space-y-2">
						<label class="flex items-center gap-2">
							<input type="checkbox" checked={item.enabled} onchange={(event) => change(items.map((entry, i) => i === index ? {...entry, enabled: event.currentTarget.checked} : entry))} />
							<span>{index + 1}. {item.type === 'random' ? $_('assistants.form.filters.random') : item.type === 'page' ? $_('notepadFilter.page') : item.type}</span>
						</label>
						{#if item.type === 'page'}
							{#each Object.keys(item.options?.notepads || {}) as alias}
								<div class="text-sm space-y-1">
									<code class="break-all">{alias}</code>
									{#if systemPrompt.includes('{{PAGE:' + alias + ':')}
										<p class="text-gray-600">{$_('notepadFilter.unlinkHelp')}</p>
									{:else}
										<button type="button" class="underline text-brand" data-unlink-notepad
											onclick={() => change(unlink(items,index,alias))}>{$_('notepadFilter.unlink',{values:{alias}})}</button>
									{/if}
								</div>
							{/each}
						{/if}
						<div class="flex flex-wrap gap-2 text-sm">
							<button class="border rounded px-2 py-1 disabled:opacity-40" type="button" disabled={index === 0 || item.type === 'page'} onclick={() => move(index, -1)} aria-label={`${$_('assistants.form.filters.up')} ${index + 1}`}>{$_('assistants.form.filters.up')}</button>
							<button class="border rounded px-2 py-1 disabled:opacity-40" type="button" disabled={index === items.length - 1 || items[index + 1]?.type === 'page'} onclick={() => move(index, 1)} aria-label={`${$_('assistants.form.filters.down')} ${index + 1}`}>{$_('assistants.form.filters.down')}</button>
							<button class="border rounded px-2 py-1" type="button" disabled={item.type === 'page' && systemPrompt.includes('{{PAGE:')} onclick={() => change(items.filter((_, i) => i !== index))} aria-label={`${$_('assistants.form.filters.remove')} ${index + 1}`}>{$_('assistants.form.filters.remove')}</button>
						</div>
					</li>
				{/each}
			</ol>
			<button class="border rounded px-3 py-1" type="button" disabled={items.length >= 20} onclick={add}>{$_('assistants.form.filters.add')}</button>
			{#if choosing}
				<Picker {items} {apply} cancel={() => choosing = false}/>
			{:else}
				<button type="button" class="border rounded px-3 py-1" data-add-notepad-filter
					onclick={() => choosing = true}>{$_('notepadFilter.add')}</button>
			{/if}
			<button class="border rounded px-3 py-1" type="button" data-preview-filters disabled={loading || !active} onclick={sample}>{$_('assistants.form.filters.preview')}</button>
		{/if}
		{#if error}<p role="alert" class="text-red-700">{error}</p>{/if}
		{#if preview !== null}
			<p class="text-sm text-gray-600">{$_('assistants.form.filters.sampleOnly')}</p>
			{#each assignments as receipt}
				<p class="text-sm font-medium break-words" data-sampled-page>{$_('notepadFilter.assigned',{values:receipt})}</p>
			{/each}
			<pre data-sampled-prompt class="whitespace-pre-wrap break-words bg-gray-50 p-3 rounded text-sm" aria-label={$_('assistants.form.filters.preview')}>{preview}</pre>
		{/if}
	</fieldset>
{:else if active || !supported}
	<p class="mb-3 text-sm text-brand">{$_('assistants.form.filters.active', {values: {count: active}})}</p>
{/if}
