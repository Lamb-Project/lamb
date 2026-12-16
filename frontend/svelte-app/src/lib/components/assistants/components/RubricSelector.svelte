<!-- src/lib/components/assistants/RubricSelector.svelte -->
<script>
	import { _ } from '$lib/i18n';

	/** @typedef {{rubric_id:string, title:string, description?:string|null, is_mine?:boolean, is_public?:boolean, is_showcase?:boolean}} Choice */
	/** @typedef {{page:number, total_pages:number, total:number, has_next:boolean, has_prev:boolean}} Pages */
	/** @typedef {{offset:number, search:string, selectedId:string, signal:AbortSignal}} Query */
	/** @type {{rubrics:Choice[], loading:boolean, error:string, selectedRubricId?:string, rubricFormat?:string,
	 * loadPage:(query:Query) => Promise<{pagination:Pages,selected:Choice|null}|undefined>}} */
	let {
		loadPage,
		rubrics = [],
		loading = false,
		error = '',
		selectedRubricId = $bindable(''),
		rubricFormat = $bindable('markdown')
	} = $props();

	let rubricSearchQuery = $state('');
	let offset = $state(0);
	let attempt = $state(0);
	let pending = $state(true);
	/** @type {Pages|null} */
	let pages = $state(null);
	let saved = $state(/** @type {Choice|null} */ (null));
	let selectedRubric = $derived(rubrics.find(row => row.rubric_id === selectedRubricId)
		?? (saved?.rubric_id === selectedRubricId ? saved : null));

	// Keep the input mounted while typing. A late reply cannot replace a newer search.
	$effect(() => {
		const search = rubricSearchQuery.trim();
		const start = offset;
		const retry = attempt;
		const controller = new AbortController();
		pending = true;
		const timer = setTimeout(async () => {
			const result = await loadPage({ offset: start, search, selectedId: selectedRubricId, signal: controller.signal });
			if (controller.signal.aborted) return;
			pages = result?.pagination ?? null;
			saved = result?.selected ?? null;
			pending = false;
			if (start && pages && start >= pages.total) offset = 0;
		}, search && !start && !retry ? 225 : 0);
		return () => {
			clearTimeout(timer);
			controller.abort();
		};
	});
</script>

<div class="mt-6 pt-6 border-t border-gray-200">
	<h4 class="text-lg font-medium text-gray-900 mb-4">
		{$_('assistants.form.rubric.label', { default: 'Select Rubric' })}
	</h4>
	<div class="mb-4">
		<label for="rubric-search" class="sr-only">
			{$_('assistants.form.rubric.search.label', { default: 'Search rubrics' })}
		</label>
		<input
			type="text"
			id="rubric-search"
			maxlength="256"
			autocomplete="off"
			bind:value={rubricSearchQuery}
			oninput={() => { offset = 0; attempt = 0; }}
			onkeydown={event => { if (event.key === 'Enter') event.preventDefault(); }}
			placeholder={$_('assistants.form.rubric.search.placeholder', {
				default: 'Search rubrics by title or description...'
			})}
			class="w-full px-4 py-2 border border-gray-300 rounded-md shadow-sm focus:ring-brand focus:border-brand sm:text-sm bg-white text-gray-900"
		/>
	</div>
	{#if pending || loading}
		<p class="text-sm text-gray-500">{$_('assistants.form.rubric.loading', { default: 'Loading rubrics...' })}</p>
	{:else if error}
		<p role="alert" class="text-sm text-red-600">{$_('assistants.form.rubric.loadFailed')}</p>
		<button type="button" class="mt-2 text-sm text-brand underline" onclick={() => attempt++}>
			{$_('assistants.form.rubric.retry')}
		</button>
	{:else if rubrics.length === 0 && !rubricSearchQuery.trim() && !selectedRubricId}
		<p class="text-sm text-gray-500">
			{$_('assistants.form.rubric.noneFound', { default: 'No rubrics available.' })}
			<a href="/evaluaitor" class="text-blue-600 hover:underline" target="_blank">
				{$_('assistants.form.rubric.createLink', { default: 'Create a rubric' })} →
			</a>
		</p>
	{:else}
		{#if selectedRubricId}
			{#if selectedRubric}
				<div class="mb-4 p-3 bg-blue-50 border border-blue-200 rounded-md">
					<div class="flex items-start justify-between">
						<div class="flex-1">
							<div class="flex items-center gap-2">
								<span class="text-sm font-semibold text-blue-900">
									{$_('assistants.form.rubric.selected', { default: 'Selected:' })}
								</span>
								<span class="text-sm font-medium text-blue-800">{selectedRubric.title}</span>
								{#if selectedRubric.is_showcase}
									<span class="text-xs">🌟</span>
								{/if}
							</div>
							{#if selectedRubric.description}
								<p class="mt-1 text-xs text-blue-700">{selectedRubric.description}</p>
							{/if}
						</div>
						<a
							href="/evaluaitor/{selectedRubric.rubric_id}"
							target="_blank"
							rel="noopener noreferrer"
							class="ml-2 text-sm text-blue-600 hover:text-blue-800 hover:underline whitespace-nowrap"
						>
							{$_('assistants.form.rubric.view', { default: 'View' })} →
						</a>
					</div>
				</div>
			{:else}
				<p role="alert" class="mb-3 text-sm text-red-700">{$_('assistants.form.rubric.unavailable')}</p>
			{/if}
		{/if}
		<div class="border rounded-md overflow-hidden">
			<div class="max-h-96 overflow-y-auto">
				<table class="min-w-full divide-y divide-gray-200">
					<thead class="bg-gray-50 sticky top-0">
						<tr>
							<th
								scope="col"
								class="w-12 px-3 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider"
								>{$_('assistants.form.rubric.table.select', { default: 'Select' })}</th
							>
							<th
								scope="col"
								class="px-3 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider"
								>{$_('assistants.form.rubric.table.title', { default: 'Title' })}</th
							>
							<th
								scope="col"
								class="px-3 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider"
								>{$_('assistants.form.rubric.table.description', { default: 'Description' })}</th
							>
							<th
								scope="col"
								class="w-24 px-3 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider"
								>{$_('assistants.form.rubric.table.type', { default: 'Type' })}</th
							>
							<th
								scope="col"
								class="w-20 px-3 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider"
								>{$_('assistants.form.rubric.table.actions', { default: 'Actions' })}</th
							>
						</tr>
					</thead>
					<tbody class="bg-white divide-y divide-gray-200">
						{#if rubrics.length === 0}
							<tr>
								<td colspan="5" class="px-3 py-4 text-sm text-gray-500 text-center">
									{$_('assistants.form.rubric.noMatches', { default: 'No rubrics match your search.' })}
								</td>
							</tr>
						{:else}
							{#each rubrics as rubric (rubric.rubric_id)}
								<tr class="hover:bg-gray-50 {selectedRubricId === rubric.rubric_id ? 'bg-blue-50' : ''}">
									<td class="px-3 py-3 whitespace-nowrap text-center">
										<input
											type="radio"
											name="rubric-selector"
											aria-label={rubric.title}
											value={rubric.rubric_id}
											bind:group={selectedRubricId}
											class="h-4 w-4 text-brand focus:ring-brand"
										/>
									</td>
									<td class="px-3 py-3">
										<div class="flex items-center gap-2">
											<span class="text-sm font-medium text-gray-900">{rubric.title}</span>
											{#if rubric.is_showcase}
												<span class="text-xs" title={$_('assistants.form.rubric.showcase')}>🌟</span>
											{/if}
										</div>
									</td>
									<td class="px-3 py-3">
										<p class="text-sm text-gray-600 line-clamp-2">{rubric.description || ''}</p>
									</td>
									<td class="px-3 py-3 whitespace-nowrap">
										{#if rubric.is_mine}
											<span
												class="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-green-100 text-green-800"
												>{$_('assistants.form.rubric.mine', { default: 'Mine' })}</span
											>
										{:else if rubric.is_public}
											<span
												class="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-gray-100 text-gray-800"
												>{$_('assistants.form.rubric.public', { default: 'Public' })}</span
											>
										{/if}
									</td>
									<td class="px-3 py-3 whitespace-nowrap text-center">
										<a
											href="/evaluaitor/{rubric.rubric_id}"
											target="_blank"
											rel="noopener noreferrer"
											class="text-sm text-blue-600 hover:text-blue-800 hover:underline"
										>
											{$_('assistants.form.rubric.view', { default: 'View' })} →
										</a>
									</td>
								</tr>
							{/each}
						{/if}
					</tbody>
				</table>
			</div>
		</div>
		{#if pages && pages.total_pages > 1}
			<div class="mt-3 flex flex-wrap items-center justify-between gap-3 text-sm">
				<button type="button" class="text-brand underline disabled:text-gray-400"
					disabled={!pages.has_prev} onclick={() => offset = Math.max(0, offset - 20)}>
					{$_('assistants.form.rubric.previous')}
				</button>
				<span aria-live="polite">
					{$_('assistants.form.rubric.page', {values:{page:pages.page, count:pages.total_pages, total:pages.total}})}
				</span>
				<button type="button" class="text-brand underline disabled:text-gray-400"
					disabled={!pages.has_next} onclick={() => offset += 20}>
					{$_('assistants.form.rubric.next')}
				</button>
			</div>
		{/if}
		{#if !selectedRubricId}
			<p class="mt-2 text-xs text-red-500">
				{$_('assistants.form.rubric.required', { default: 'Please select a rubric' })}
			</p>
		{/if}
		<div class="mt-6 pt-4 border-t border-gray-200">
			<div class="block text-sm font-medium text-gray-700 mb-3">
				{$_('assistants.form.rubric.format.label', { default: 'Rubric Format for LLM' })}
			</div>
			<div class="flex gap-6">
				<label class="flex items-center cursor-pointer">
					<input
						type="radio"
						bind:group={rubricFormat}
						value="markdown"
						class="h-4 w-4 text-brand focus:ring-brand mr-2"
					/>
					<span class="text-sm text-gray-900">
						{$_('assistants.form.rubric.format.markdown', { default: 'Markdown (table format)' })}
					</span>
				</label>
				<label class="flex items-center cursor-pointer">
					<input
						type="radio"
						bind:group={rubricFormat}
						value="json"
						class="h-4 w-4 text-brand focus:ring-brand mr-2"
					/>
					<span class="text-sm text-gray-900">
						{$_('assistants.form.rubric.format.json', { default: 'JSON (structured data)' })}
					</span>
				</label>
			</div>
			<p class="mt-2 text-xs text-gray-500">
				{$_('assistants.form.rubric.format.help', {
					default:
						'Choose the format that works best with your selected LLM. You can test both to see which produces better results.'
				})}
			</p>
		</div>
	{/if}
</div>
