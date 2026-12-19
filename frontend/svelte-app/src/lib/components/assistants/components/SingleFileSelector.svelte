<!-- src/lib/components/assistants/SingleFileSelector.svelte -->
<script lang="ts">
	import { onDestroy } from 'svelte';
	import { _ } from '$lib/i18n';
	import { apiFetch } from '$lib/services/apiClient';

	let {
		userFiles = [],
		visionEnabled = false,
		selectedFilePath = $bindable(''),
		loading = false,
		error = '',
		formState,
		onFilesChanged
	}: {
		userFiles?: { name:string, path:string }[]
		visionEnabled?: boolean
		selectedFilePath?: string
		loading?: boolean
		error?: string
		formState?: string
		onFilesChanged?: () => unknown
	} = $props();

	const picture = (name:string) => /\.(?:png|jpe?g|gif|webp)$/i.test(name);
	const key = (name:string) => $_('assistants.form.singleFile.' + name);

	let fileUploadLoading = $state(false);
	let fileUploadError = $state('');
	const controller = new AbortController();
	const { signal } = controller;
	onDestroy(() => controller.abort());
	// A choice made after the upload started takes precedence, even if the
	// teacher changed their mind twice and returned to the original file.
	let choiceRevision = 0;

	async function handleFileUpload(event:Event) {
		const input = event.target;
		if (
			!input ||
			!(input instanceof HTMLInputElement) ||
			!input.files ||
			input.files.length === 0
		)
			return;
		const file = input.files[0];
		if (!file) return;
		if (picture(file.name) && !visionEnabled) {
			fileUploadError = 'needVision';
			input.value = '';
			return;
		}
		const started = choiceRevision;
		fileUploadLoading = true;
		fileUploadError = '';
		const formData = new FormData();
		formData.append('file', file);
		try {
			const response = await apiFetch('/files/upload', {
				method: 'POST',
				body: formData,
				signal
			});
			if (signal.aborted) return;
			if (!response.ok) {
				fileUploadError = ({409:'duplicate',413:'tooLarge',415:'invalid',422:'noText',503:'readerBusy'} as Record<number,string>)[response.status] || 'failed';
				return;
			}
			const data = await response.json();
			if (signal.aborted) return;
			await onFilesChanged?.();
			if (!signal.aborted && started === choiceRevision && data.path) {
				selectedFilePath = data.path;
			}
		} catch (err) {
			if (signal.aborted || (err instanceof Error && err.message.startsWith('Session expired'))) return;
			fileUploadError = 'failed';
		} finally {
			if (!signal.aborted) {
				input.value = '';
				fileUploadLoading = false;
			}
		}
	}
</script>

<div>
	<h4 class="block text-sm font-medium text-gray-700 mb-1">
		{$_('assistants.form.singleFile.label', { default: 'Select File' })}
	</h4>
	<div class="mb-4">
		<label for="file-upload" class="block text-sm text-gray-700">{$_('assistants.form.singleFile.upload', { default: 'Upload New File' })}</label>
		<div class="mt-1 flex items-center">
			<input
				id="file-upload"
				type="file"
				accept={'.txt,.json,.md,.pdf,.docx' + (visionEnabled ? ',.png,.jpg,.jpeg,.gif,.webp' : '')}
				class="block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-md file:border-0 file:text-sm file:font-semibold file:bg-gray-50 file:text-gray-700 hover:file:bg-gray-100 disabled:cursor-not-allowed"
				onchange={handleFileUpload}
				disabled={loading || fileUploadLoading}
			/>
			{#if fileUploadLoading}
				<span class="ml-2 text-sm text-gray-500">{$_('assistants.form.singleFile.uploading', { default: 'Uploading...' })}</span>
			{/if}
		</div>
		<p class="mt-1 text-xs text-gray-600">{key('formats')}</p>
		{#if !visionEnabled && (picture(selectedFilePath) || userFiles.some(file => picture(file.name)))}
			<p class="mt-1 text-xs text-amber-900">{key('needVision')}</p>
		{/if}
		{#if fileUploadError}
			<p role="alert" class="mt-1 text-sm text-red-600">{key(fileUploadError)}</p>
		{/if}
	</div>
	{#if loading}
		<p class="text-sm text-gray-500">{$_('assistants.form.singleFile.loading', { default: 'Loading files...' })}</p>
	{:else if error}
		<p class="text-sm text-red-600">{$_('assistants.form.singleFile.error', { default: 'Error loading files:' })} {error}</p>
	{:else if userFiles.length === 0}
		<p class="text-sm text-gray-500">{$_('assistants.form.singleFile.noneFound', { default: 'No files found. Please upload a file.' })}</p>
	{:else}
		<div class="mt-2 space-y-2 max-h-48 overflow-y-auto border rounded p-2">
			{#each userFiles as file (file.path)}
				<label class="flex items-center space-x-2 p-1 cursor-pointer {selectedFilePath === file.path ? 'bg-blue-50' : 'hover:bg-gray-50'}">
					<input type="radio" name="file-selector" value={file.path} bind:group={selectedFilePath}
						onchange={() => { choiceRevision++; }}
						disabled={!visionEnabled && picture(file.name)}
						class="h-4 w-4 text-brand rounded focus:ring-brand" />
					<span class="text-sm text-gray-700">{file.name}</span>
				</label>
			{/each}
		</div>
		{#if !selectedFilePath && formState === 'edit'}
			<p class="mt-1 text-xs text-red-500">{$_('assistants.form.singleFile.required', { default: 'Please select a file' })}</p>
		{/if}
	{/if}
</div>
