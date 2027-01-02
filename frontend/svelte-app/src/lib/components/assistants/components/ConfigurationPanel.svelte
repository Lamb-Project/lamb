<!-- src/lib/components/assistants/ConfigurationPanel.svelte -->
<script>
	import { _ } from '$lib/i18n';
	import { tick } from 'svelte';
	import { assistantConfigStore } from '$lib/stores/assistantConfigStore';
	import { customChoices, roleChoice } from '../logic/modelChoice.js';
	import { visionSupport } from '$lib/utils/visionInput';
	import { hasRagOptions } from '$lib/utils/ragProcessorHelpers.js';
	import {
		extractModelsMetadata
	} from '../logic/assistantFormUtils.svelte.js';
	import RagOptionsPanel from './RagOptionsPanel.svelte';
	import PromptFiltersPanel from './PromptFiltersPanel.svelte';

	let {
		formState,
		promptFilters = $bindable(null),
		systemPrompt = $bindable(''),
		availableModels = [],
		isAdvancedMode = $bindable(false),
		promptProcessors = [],
		connectorsList = [],
		ragProcessors = [],
		selectedPromptProcessor = $bindable(''),
		modelRole = $bindable('named'),
		modelNotice = $bindable(''),
		selectedConnector = $bindable(''),
		selectedLlm = $bindable(''),
		temperature = $bindable('standard'),
		attachmentLimit = $bindable(/** @type {number|undefined} */ (undefined)),
		selectedRagProcessor = $bindable(''),
		visionEnabled = $bindable(false),
		retrievedImages = $bindable(false),
		citedDocuments = $bindable(false),
		RAG_Top_k = $bindable(3),
		ownedKnowledgeBases = [],
		sharedKnowledgeBases = [],
		selectedKnowledgeBases = $bindable([]),
		loadingKnowledgeBases = false,
		knowledgeBaseError = '',
		onchange
	} = $props();

	let currentConnectorMetadata = $derived.by(() => {
		const connectorData = $assistantConfigStore?.systemCapabilities?.connectors?.[selectedConnector];
		return connectorData?.metadata || null;
	});

	let currentModelsMetadata = $derived.by(() => {
		const connectorData = $assistantConfigStore?.systemCapabilities?.connectors?.[selectedConnector];
		return extractModelsMetadata(connectorData) || [];
	});

	let currentModelMetadata = $derived(currentModelsMetadata.find((m) => m.id === selectedLlm) || null);
	let showRagOptions = $derived(hasRagOptions(selectedRagProcessor));
	const imagesPermitted = $derived($assistantConfigStore?.systemCapabilities?.retrieved_images === true);
	const unavailableImage = $derived(selectedConnector === 'banana_img');
	const vision = $derived(visionSupport(selectedConnector, currentConnectorMetadata, currentModelMetadata));

	$effect(() => {
		if (vision === 'unsupported' && visionEnabled) visionEnabled = false;
	});

	const roles = $derived($assistantConfigStore?.systemCapabilities?.model_roles);

	/** @param {string} value */
	function chooseRole(value) {
		modelRole = value;
		modelNotice = '';
		if (value !== 'named') {
			const choice = roleChoice(value, $assistantConfigStore);
			selectedConnector = choice.selectedConnector;
			selectedLlm = choice.selectedLlm;
		}
		onchange?.();
	}

	const custom = $derived(customChoices($assistantConfigStore?.systemCapabilities));
	const customValue = $derived(selectedLlm ? JSON.stringify([selectedConnector, selectedLlm]) : '');
	const customListed = $derived(
		custom.some(({ connector, models }) => connector === selectedConnector && models.includes(selectedLlm)));

	/** @param {string} value */
	function chooseCustom(value) {
		[selectedConnector, selectedLlm] = JSON.parse(value);
		handleConnectorChange();
	}

	async function handleConnectorChange() {
		await tick();
		if (!availableModels.includes(selectedLlm)) {
			selectedLlm = availableModels.length > 0 ? availableModels[0] : '';
		}
		if (vision === 'unavailable' || vision === 'unsupported') visionEnabled = false;
		onchange?.();
	}

</script>

	<div class="mb-3">
		<label class="inline-flex items-center cursor-pointer">
			<input type="checkbox" bind:checked={isAdvancedMode} class="sr-only peer" />
			<div class="relative w-11 h-6 bg-gray-200 peer-focus:outline-none peer-focus:ring-4 peer-focus:ring-blue-300 dark:peer-focus:ring-blue-800 rounded-full peer dark:bg-gray-700 peer-checked:after:translate-x-full rtl:peer-checked:after:-translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:start-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all dark:border-gray-600 peer-checked:bg-blue-600"></div>
			<span class="ms-3 text-sm font-medium text-gray-900 dark:text-gray-300">
				{$_('assistants.form.advancedMode') || 'Advanced Mode'}
			</span>
		</label>
	</div>

<PromptFiltersPanel bind:definition={promptFilters} {isAdvancedMode} bind:systemPrompt processor={selectedPromptProcessor} {onchange} />

<fieldset class="border p-4 rounded-md space-y-4">
	<legend class="text-lg font-medium text-brand px-1">{$_('assistants.form.configSection.title', { default: 'Configuration' })}</legend>

	<div>
		<label for="model-role" class="block text-sm font-medium text-gray-700">{$_('modelChoice.label')}</label>
		<select id="model-role" name="model_role" value={modelRole}
			aria-describedby="model-role-help" onchange={(event) => chooseRole(event.currentTarget.value)}
			class="mt-1 block w-full pl-3 pr-10 py-2 text-base border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-brand focus:border-brand sm:text-sm bg-white text-gray-900">
			<option value="default">{$_('modelChoice.default')}</option>
			<option value="fast">{$_('modelChoice.fast')}</option>
			<option value="named">{$_('modelChoice.named')}</option>
		</select>
		<div id="model-role-help" class="mt-1 text-sm text-gray-600" aria-live="polite">
			{#if modelNotice === 'replaced'}
				<p class="text-amber-900" data-testid="model-replaced">{$_('modelChoice.replaced')}</p>
			{:else if modelNotice === 'imported'}
				<p data-testid="model-imported">{$_('modelChoice.imported')}</p>
			{/if}
			{#if modelRole !== 'named' && roles?.[modelRole] === null}
				<p class="text-amber-900" data-testid="model-missing">{$_('modelChoice.missing')}</p>
			{:else if modelRole === 'fast' && roles?.fast?.uses_default}
				<p data-testid="model-fallback">{$_('modelChoice.fallback')}</p>
			{:else if modelRole !== 'named' && !modelNotice}
				<p>{$_('modelChoice.explain')}</p>
			{/if}
		</div>
	</div>

	{#if !isAdvancedMode && modelRole === 'named'}
		<div>
			<label for="custom-model" class="block text-sm font-medium text-gray-700">{$_('modelChoice.named')}</label>
			<select id="custom-model" value={customValue}
				aria-describedby="custom-model-help" onchange={(event) => chooseCustom(event.currentTarget.value)}
				class="mt-1 block w-full pl-3 pr-10 py-2 text-base border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-brand focus:border-brand sm:text-sm bg-white text-gray-900">
				{#if !selectedLlm}
					<option value="" disabled>{$_(custom.length ? 'modelChoice.select' : 'modelChoice.missing')}</option>
				{:else if !customListed}
					<option value={customValue}>{unavailableImage ? $_('assistants.form.vision.imageUnavailable') : `${selectedLlm} (${$_('modelChoice.saved')})`}</option>
				{/if}
				{#if custom.length > 1}
					{#each custom as { connector, models } (connector)}
						<optgroup label={connector}>
							{#each models as model (model)}
								<option value={JSON.stringify([connector, model])}>{model}</option>
							{/each}
						</optgroup>
					{/each}
				{:else}
					{#each custom[0]?.models ?? [] as model (model)}
						<option value={JSON.stringify([custom[0].connector, model])}>{model}</option>
					{/each}
				{/if}
			</select>
		</div>
	{/if}

	{#if isAdvancedMode && modelRole === 'named'}
		<div>
			<label for="connector" class="block text-sm font-medium text-gray-700">{$_('assistants.form.connector.label', { default: 'Connector' })}</label>
			<select id="connector" name="connector" bind:value={selectedConnector}
				onchange={() => { onchange?.(); handleConnectorChange(); }}
				class="mt-1 block w-full pl-3 pr-10 py-2 text-base border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-brand focus:border-brand sm:text-sm bg-white text-gray-900">
				{#if !selectedConnector}
					<option value="" disabled>{$_('modelChoice.select')}</option>
				{:else if unavailableImage}
					<option disabled value={selectedConnector}>{$_('assistants.form.vision.imageUnavailable')}</option>
				{:else if selectedConnector && !connectorsList.includes(selectedConnector)}
					<option value={selectedConnector}>{selectedConnector} ({$_('modelChoice.saved')})</option>
				{/if}
				{#each connectorsList as connectorName (connectorName)}
					<option value={connectorName}>{connectorName}</option>
				{/each}
			</select>
			{#if currentConnectorMetadata?.description}
				<p class="mt-1 text-xs text-gray-500 italic">{currentConnectorMetadata.description}</p>
			{/if}
		</div>

		<div>
			<label for="llm" class="block text-sm font-medium text-gray-700">{$_('assistants.form.llm.label', { default: 'Language Model (LLM)' })}</label>
			<select id="llm" name="llm" bind:value={selectedLlm} onchange={onchange}
				disabled={availableModels.length === 0}
				class="mt-1 block w-full pl-3 pr-10 py-2 text-base text-gray-900 border border-gray-300 focus:outline-none focus:ring-brand focus:border-brand sm:text-sm rounded-md bg-white">
				{#if !unavailableImage && selectedLlm && !availableModels.includes(selectedLlm)}
					<option value={selectedLlm}>{selectedLlm} ({$_('modelChoice.saved')})</option>
				{/if}
				{#if availableModels.length > 0}
					{#each availableModels as model (model)}
						<option value={model}>{model}</option>
					{/each}
				{:else}
					<option value="" disabled>{$_('assistants.form.llm.noneAvailable', { default: 'No models available for selected connector' })}</option>
				{/if}
			</select>
		</div>
	{/if}

	{#if modelRole === 'named' && !unavailableImage && selectedConnector !== 'bypass'}
		<p id="custom-model-help" class="text-sm text-gray-600">{$_('modelChoice.later')}</p>
	{/if}

	{#if isAdvancedMode || formState === 'edit'}
		<div>
			<label for="prompt-processor" class="block text-sm font-medium text-gray-700">{$_('assistants.form.promptProcessor.label', { default: 'Prompt Processor' })}</label>
			<select id="prompt-processor" name="prompt_processor" bind:value={selectedPromptProcessor} onchange={onchange}
				class="mt-1 block w-full pl-3 pr-10 py-2 text-base border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-brand focus:border-brand sm:text-sm bg-white text-gray-900">
				{#each promptProcessors as processor (processor)}
					<option value={processor}>{processor}</option>
				{/each}
			</select>
		</div>
	{/if}

	{#if isAdvancedMode}
		<div>
			<label for="attachment-limit" class="block text-sm font-medium text-gray-700">{$_('chatFiles.assistant')}</label>
			<input id="attachment-limit" type="number" step="any" min={1/1048576} max="50"
				bind:value={attachmentLimit} {onchange} aria-describedby="attachment-hint"
				class="mt-1 w-32 rounded-md border border-gray-300 p-2 text-sm" />
			<p id="attachment-hint" class="mt-1 text-xs text-gray-600">{$_('chatFiles.inherit')}</p>
		</div>
	{/if}

	{#if isAdvancedMode && (selectedConnector === 'openai' || selectedConnector === 'ollama')}
		{#if currentModelMetadata?.accepts_temperature === true}
			<fieldset class="space-y-2" data-testid="temperature">
				<legend class="text-sm font-medium text-gray-700">{$_('assistants.form.temperature.label')}</legend>
				{#each ['lowest', 'standard', 'high'] as preset}
					<label class="flex items-start gap-2 cursor-pointer text-sm">
						<input type="radio" name="temperature" value={preset} bind:group={temperature} {onchange}
							class="mt-1 text-brand focus:ring-brand" />
						<span>
							<span class="block font-medium text-gray-800">{$_('assistants.form.temperature.' + preset)}</span>
							<span class="block text-gray-600">{$_('assistants.form.temperature.' + preset + 'Help')}</span>
						</span>
					</label>
				{/each}
			</fieldset>
		{:else if currentModelMetadata?.accepts_temperature === false}
			<p class="text-sm text-gray-600" data-testid="temperature-fixed">{$_('assistants.form.temperature.fixed')}</p>
		{/if}
	{/if}

	{#if unavailableImage}
		<p role="alert" class="text-sm text-amber-900">{$_('assistants.form.vision.imageUnavailable')}</p>
	{:else if vision === 'unsupported'}
		<p class="text-sm text-gray-600" data-testid="vision-unavailable">{$_('assistants.form.vision.unsupported')}</p>
	{:else if vision !== 'unavailable' || visionEnabled}
		<div class="mb-3">
			<label class="inline-flex items-start cursor-pointer">
				<input type="checkbox" bind:checked={visionEnabled} onchange={onchange} class="sr-only peer" />
				<div class="relative w-11 h-6 bg-gray-200 peer-focus:outline-none peer-focus:ring-4 peer-focus:ring-blue-300 dark:peer-focus:ring-blue-800 rounded-full peer dark:bg-gray-700 peer-checked:after:translate-x-full rtl:peer-checked:after:-translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:start-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all dark:border-gray-600 peer-checked:bg-blue-600 shrink-0 mt-0.5"></div>
				<div class="ms-3">
					<span class="text-sm font-medium text-gray-900 dark:text-gray-300">{$_('assistants.form.vision.label', { default: 'Enable Vision Capability' })}</span>
					<p class="text-xs text-gray-500 mt-1">
						{#if vision === 'unconfirmed' && visionEnabled}
							<span data-testid="vision-unconfirmed">{$_('assistants.form.vision.unconfirmed')}</span>
						{:else}
							{$_('assistants.form.vision.description', { default: 'Allow this assistant to process images alongside text messages' })}
						{/if}
					</p>
				</div>
			</label>
		</div>
	{/if}

	<div>
		<label for="rag-processor" class="block text-sm font-medium text-gray-700">{$_('assistants.form.ragProcessor.label')}</label>
		<select id="rag-processor" bind:value={selectedRagProcessor} onchange={onchange}
			class="mt-1 block w-full pl-3 pr-10 py-2 text-base text-gray-900 border border-gray-300 focus:outline-none focus:ring-brand focus:border-brand sm:text-sm rounded-md bg-white">
			{#if selectedRagProcessor && !ragProcessors.includes(selectedRagProcessor)}
				<option value={selectedRagProcessor}>{selectedRagProcessor} ({$_('modelChoice.saved')})</option>
			{/if}
			{#each ragProcessors as processor (processor)}
				<option value={processor}>{processor.replace(/_/g, ' ').replace(/\b\w/g, (/** @type {string} */ l) => l.toUpperCase())}</option>
			{/each}
		</select>
	</div>

	{#if showRagOptions}
		<RagOptionsPanel
			{selectedRagProcessor}
			bind:RAG_Top_k
			{ownedKnowledgeBases}
			{sharedKnowledgeBases}
			bind:selectedKnowledgeBases
			loadingKnowledgeBases={loadingKnowledgeBases}
			knowledgeBaseError={knowledgeBaseError}
		/>
		{#if selectedRagProcessor === 'context_aware_rag'}
			<label class="flex items-start gap-2 text-sm">
				<input type="checkbox" bind:checked={citedDocuments} {onchange}
					class="mt-1 rounded border-gray-300 text-brand focus:ring-brand" />
				<span>
					<span class="block font-medium text-gray-800">{$_('assistants.form.citedDocuments.label')}</span>
					<span class="block text-gray-600">{$_('assistants.form.citedDocuments.help')}</span>
				</span>
			</label>
		{/if}
		{#if selectedRagProcessor === 'context_aware_rag' && visionEnabled}
			<!-- A saved choice stays in view without the permission, to take it out. -->
			{#if imagesPermitted || retrievedImages}
				<label class="flex items-start gap-2 text-sm">
					<input type="checkbox" bind:checked={retrievedImages} {onchange}
						class="mt-1 rounded border-gray-300 text-brand focus:ring-brand" />
					<span>
						<span class="block font-medium text-gray-800">{$_('assistants.form.retrievedImages.label')}</span>
						<span class="block text-gray-600">{$_('assistants.form.retrievedImages.' + (imagesPermitted ? 'help' : 'notAllowed'))}</span>
					</span>
				</label>
			{/if}
		{/if}
	{/if}
</fieldset>
