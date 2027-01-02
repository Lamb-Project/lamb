<!-- src/lib/components/assistants/AssistantForm.svelte -->
<script>
	import { onDestroy, untrack } from 'svelte';
	import { clearWorkspaceDirty } from '$lib/services/frontendManage';
	import { _, locale } from '$lib/i18n';
	import { promptStarter, followsPluginDefault, isStarter, lacksContext } from './logic/promptStarters.js';
	import { assistantConfigStore } from '$lib/stores/assistantConfigStore';
	import { get } from 'svelte/store';
	import { createAssistant, updateAssistant, validatePromptFilters, UnconfirmedAssistantSave } from '$lib/services/assistantService';
	import { modelChoices, providerChoices, savedChoice } from './logic/modelChoice.js';
	import { extractModelsFromConnectorData } from './logic/assistantFormUtils.svelte.js';
	import { isKbBasedRag, isRubricRag, usesOldMaterial } from '$lib/utils/ragProcessorHelpers.js';
	import { validateImportedAssistant } from './logic/importAssistantValidator.js';
	import { createAssistantFormState, resetFormFieldsToDefaults, populateFormFields, revertToInitial, restoreSavedSource, clearRagDependentState, handleFieldChange } from './logic/assistantFormState.svelte.js';
	import { fetchKnowledgeBases, fetchRubricsList } from './logic/assistantFormFetchers.js';
	import { isLegacy } from '$lib/services/knowledgeDocuments';
	import { getAssistantMetadataObject } from '$lib/utils/assistantData';
	import { validateSubmission, buildAssistantPayload } from './logic/assistantFormSubmit.js';
	import AssistantFormHeader from './components/AssistantFormHeader.svelte';
	import AssistantNameField from './components/AssistantNameField.svelte';
	import AssistantDescriptionField from './components/AssistantDescriptionField.svelte';
	import AssistantPromptFields from './components/AssistantPromptFields.svelte';
	import FixedDocument from './components/FixedDocument.svelte';
	import PromptExample from './components/PromptExample.svelte';
	import RubricSelector from './components/RubricSelector.svelte';
	import ConfigurationPanel from './components/ConfigurationPanel.svelte';
	import FormActions from './components/FormActions.svelte';

	// Ignore results that arrive after leaving the assistant editor (#352).
	const editor = new AbortController();
	/** @type {ReturnType<typeof setTimeout> | undefined} */
	let importMessageTimer;
	onDestroy(() => {
		editor.abort();
		clearTimeout(importMessageTimer);
	});

	// --- Props ---
	// Use $props for Svelte 5 runes mode
	let {
		assistant = null,
		onFormSuccess = /** @type {(e: { assistantId: number }) => void} */ (() => {}),
		onCancel = /** @type {() => void} */ (() => {})
	} = $props();

	// --- Reactive form state (extracted to hook) ---
	const form = createAssistantFormState();

	// One editor can be reused for another assistant before a save returns.
	let editorVersion = 0;
	let unconfirmedSave = $state(false);
	onDestroy(() => { editorVersion++; });

	// --- Derived values (component-level, depend on store) ---
	let availableModels = $derived(modelChoices($assistantConfigStore?.systemCapabilities, form.selectedConnector));

	// --- Reactive UI Logic ---
	const showRubricSelector = $derived(isRubricRag(form.selectedRagProcessor));

	/** A rubric assistant saved the earlier way, with the rubric at {context}, keeps its template (#577). */
	function savedTheEarlierWay() {
		const saved = form.initialAssistantData;
		if (form.formState !== 'edit' || !saved || !(saved.prompt_template || '').includes('{context}')) return false;
		try {
			return isRubricRag(JSON.parse(saved.metadata || saved.api_callback || '{}').rag_processor);
		} catch {
			return false;
		}
	}
	// LAMB adds the rubric at the end of the system prompt, so the template is the input and nothing else.
	const rubricTemplateFixed = $derived(showRubricSelector && !savedTheEarlierWay());
	// Follow the selected source and UI language only on an untouched new draft.
	let followStarter = $state(false);
	/** @type {string | null} */
	let beforeRubric = $state(null);
	const suggestion = $derived(promptStarter(
		$assistantConfigStore.systemCapabilities?.rag_prompt_starters,
		form.selectedPromptProcessor, form.selectedRagProcessor, $locale
	));

	// An edited assistant keeps its template until the teacher chooses another source.
	let savedSource = $state(/** @type {string | null} */ (null));
	/** @type {string | null} */
	let lastSource = null;

	function showSaved() {
		populateFormFields(form, form.initialAssistantData, () => availableModels);
		savedSource = lastSource = form.configInitialized ? form.selectedRagProcessor : null;
	}

	function followSource() {
		const source = form.selectedRagProcessor;
		if (savedSource === null || source === lastSource) return;
		lastSource = source;
		const starters = $assistantConfigStore.systemCapabilities?.rag_prompt_starters;
		const untouched = form.selectedPromptProcessor === 'simple_augment' && isStarter(starters, form.prompt_template);
		if (source === savedSource) {
			restoreSavedSource(form);
			if (untouched) form.prompt_template = form.initialAssistantData.prompt_template || '';
		} else if (untouched) {
			form.prompt_template = suggestion;
		}
	}

	function startNewDraft() {
		resetFormFieldsToDefaults(form, () => availableModels);
		beforeRubric = null;
		followStarter = followsPluginDefault(get(assistantConfigStore).configDefaults?.config?.prompt_template);
	}

	function keepTemplate() {
		followStarter = false;
		beforeRubric = null;
	}

	$effect(() => {
		if (!form.configInitialized) return;
		if (rubricTemplateFixed) {
			if (beforeRubric === null) beforeRubric = form.prompt_template;
			if (form.prompt_template !== '{user_input}') form.prompt_template = '{user_input}';
			return;
		}
		if (beforeRubric !== null) {
			form.prompt_template = beforeRubric;
			beforeRubric = null;
		}
		// The text itself must not be a dependency. A binding can update it
		// before Svelte dispatches the teacher's input handler.
		if (form.formState === 'create' && followStarter && suggestion) {
			form.prompt_template = suggestion;
		}
		if (form.formState === 'edit' && form.selectedRagProcessor) untrack(followSource);
	});

	// --- Fetcher wrappers ---
	async function doFetchKnowledgeBases() {
		await fetchKnowledgeBases(form, editor.signal);
	}

	/** @param {Parameters<typeof fetchRubricsList>[1]} page */
	async function doFetchRubricsList(page) {
		if (editor.signal.aborted || page?.signal?.aborted) return;
		return fetchRubricsList(form, page);
	}

	// Refresh on each new editor. Organization policy can change while Creator is open.
	let requestedFor = $state(/** @type {string | null} */ (null));
	$effect(() => {
		const identity = assistant ? String(assistant.id) : 'create';
		if (identity === requestedFor) return;
		requestedFor = identity;
		form.configInitialized = false;
		void assistantConfigStore.loadConfig();
	});

	// --- Store Integration and Initialization ---
	$effect(() => {
		const assistantIdChanged = assistant?.id !== form.initialAssistantData?.id;
		const assistantNullStatusChanged = (assistant === null && form.initialAssistantData !== null) || (assistant !== null && form.initialAssistantData === null);

		// Check if the assistant data content has changed (not just ID)
		// Use an explicit if guard so the minifier cannot break the short-circuit
		// logic. A && B && (C || D || ...) can be rearranged by the bundler into
		// (A && B && C) || D || ..., which crashes when assistant is null.
		let assistantDataChanged = false;
		if (assistant && form.initialAssistantData) {
			assistantDataChanged =
				assistant.system_prompt !== form.initialAssistantData.system_prompt ||
				assistant.prompt_template !== form.initialAssistantData.prompt_template ||
				assistant.enabled !== form.initialAssistantData.enabled ||
				assistant.published !== form.initialAssistantData.published ||
				assistant.name !== form.initialAssistantData.name ||
				assistant.description !== form.initialAssistantData.description;
		}

		if (assistantIdChanged || assistantNullStatusChanged || assistantDataChanged) {
			editorVersion++;
			unconfirmedSave = false;
			form.formLoading = false;
			if (assistant) {
				keepTemplate();
				form.initialAssistantData = { ...assistant };
				form.formState = 'edit';
				form.previousAssistantId = assistant.id;
				// Reset dirty state when loading a different assistant
				form.formDirty = false;

				showSaved();
				form.formError = '';
				form.successMessage = '';
			} else {
				form.formState = 'create';
				form.initialAssistantData = null;
				form.previousAssistantId = null;
				form.formDirty = false;
				if (form.configInitialized) {
					startNewDraft();
				}
			}
		} else {
			// FIX: Prevent unnecessary repopulation that causes field resets
			// Svelte 5's reactivity can cause prop reference changes even when data hasn't changed
			// Only repopulate basic text fields, NOT the configuration dropdowns
			// Configuration dropdowns (connector, llm, rag processor, etc.) should only be
			// populated on initial load or explicit assistant change (handled above)
			if (assistant && !form.formDirty) {
				// The only case where we'd repopulate is on actual ID change (handled above)
			} else if (assistant && form.formDirty) {
				// User has edits, don't overwrite
			}
		}
	});

	// React to config becoming available
	$effect(() => {
		const state = $assistantConfigStore;
		if (!state.loading && state.systemCapabilities && state.configDefaults && !form.configInitialized) {
			const capabilities = state.systemCapabilities;

			form.promptProcessors = capabilities.prompt_processors || [];
			form.connectorsList = providerChoices(capabilities);
			form.ragProcessors = capabilities.rag_processors || [];

			form.configInitialized = true;

			if (form.formState === 'create') {
				startNewDraft();
			} else {
				showSaved();
			}
		}
	});

	// FIX FOR ISSUE #96: Effect to apply pending KB selections when list becomes available
	$effect(() => {
		// Apply pending selections AFTER fetch completes (not just when arrays have items)
		// This handles cases where user has no KBs or KBs were deleted
		if (form.pendingKBSelections !== null && form.kbFetchAttempted && !form.loadingKnowledgeBases) {
			// One of the old KB Server that no longer exists could not be taken out by hand.
			const known = [...form.ownedKnowledgeBases, ...form.sharedKnowledgeBases].map((kb) => String(kb.id));
			form.selectedKnowledgeBases = form.pendingKBSelections.filter((id) => !isLegacy(id) || known.includes(id));
			form.pendingKBSelections = null; // Clear pending state
		}
	});

	// Effect to fetch KBs when RAG processor changes
	$effect(() => {
		if ((isKbBasedRag(form.selectedRagProcessor)) && form.configInitialized) {
			// Trigger fetch only if we land on a processor that uses them and haven't attempted the fetch yet
			if (!form.kbFetchAttempted && !form.loadingKnowledgeBases) { // Check attempted flag, ignore error here
				doFetchKnowledgeBases();
			} else {
				// Already attempted or loading
			}
		} else if (!isRubricRag(form.selectedRagProcessor)) {
			// Clear KB state AND reset attempted flag if RAG processor changes away
			clearRagDependentState(form);
		}
	});

	// --- Mode Switching Functions ---
	function switchToViewMode() {
		// Revert fields to initial state
		revertToInitial(form, () => availableModels);
		onCancel();
	}

	const savedDocument = $derived(getAssistantMetadataObject(form.initialAssistantData).fixed_document || '');

	/** The server checks a new choice too. This says it in the teacher's language. */
	function documentProblem() {
		const problem = form.fixedDocument && form.fixedDocument !== savedDocument && form.fixedDocumentFound?.problem;
		return problem ? $_(`fixedDocument.problem.${problem}`, {
			values: { limit: form.fixedDocumentFound.limit.toLocaleString($locale || 'en') } }) : null;
	}

	// --- Event Handlers ---

	/**
	 * @typedef {import('$lib/services/knowledgeBaseService').KnowledgeBase} KnowledgeBase
	 */

	/**
	 * @typedef {Object} AssistantResponse - Defines the structure of an assistant object from API
	 * @property {number} id
	 * @property {string} name
	 * @property {string} [description]
	 * // Add other expected fields from the createAssistant/updateAssistant response if known
	 */

	/**
	 * Handles form submission (Create or Update).
	 * @param {Event} event - The form submission event.
	 */
	async function handleSubmit(event) {
		event.preventDefault();
		if (form.formLoading) return;
		const submittedForm = event.currentTarget;
		const version = editorVersion;
		const isCurrent = () => version === editorVersion;
		unconfirmedSave = false;
		form.formError = '';
		form.successMessage = '';
		form.formLoading = true;

		try {
			const validationError = form.modelRole === 'named' && (!form.selectedConnector || !form.selectedLlm)
				? $_('modelChoice.select') : usesOldMaterial(form.selectedRagProcessor, form.selectedKnowledgeBases)
				? $_('knowledge.oldMaterial') : documentProblem() || validateSubmission(form);
			if (validationError) {
				form.formError = validationError;
				return;
			}

			// Resolve model availability at completion time so an outage cannot block editing.
			const assistantDataPayload = buildAssistantPayload(form);
			if (form.formState === 'edit' && form.initialAssistantData?.id) {
				await updateAssistant(form.initialAssistantData.id, assistantDataPayload);
				if (!isCurrent()) return;
				form.successMessage = 'Assistant updated successfully!';
				clearWorkspaceDirty(submittedForm);
				form.formDirty = false;

				form.initialAssistantData = {
					...form.initialAssistantData,
					...assistantDataPayload,
					metadata: JSON.parse(assistantDataPayload.metadata)
				};
				showSaved();
				onFormSuccess({ assistantId: form.initialAssistantData.id });
			} else if (form.formState === 'create') {
				const createResponse = await createAssistant(assistantDataPayload);
				if (!isCurrent()) return;
				form.successMessage = 'Assistant created successfully!';
				clearWorkspaceDirty(submittedForm);
				form.formDirty = false;

				onFormSuccess({ assistantId: createResponse.assistant_id });
			} else {
				throw new Error('Invalid form state for submission.');
			}
		} catch (error) {
			if (!isCurrent()) return;
			unconfirmedSave = error instanceof UnconfirmedAssistantSave;
			if (!unconfirmedSave) {
				form.formError = error instanceof Error ? error.message : $_('assistants.form.saveFailed');
			}
			form.successMessage = '';
		} finally {
			if (isCurrent()) form.formLoading = false;
		}
	}

	// --- Import Functionality ---

	/**
	 * Handles file selection for import.
	 * @param {Event} event
	 */
	function handleFileSelect(event) {
		const inputElement = /** @type {HTMLInputElement} */ (event.target);
		const files = inputElement.files;
		form.importError = ''; // Clear previous import errors
		let validationLog = ['Starting validation...'];

		if (files && files.length > 0) {
			const file = files[0];

			if (file.type !== 'application/json' && !file.name.toLowerCase().endsWith('.json')) {
				form.importError = $_('assistants.form.import.invalidFile', { default: 'Invalid file type. Please select a .json file.' });
				console.error(form.importError);
				inputElement.value = ''; // Clear the input
				return;
			}

			const reader = new FileReader();

			reader.onload = async (e) => {
				if (editor.signal.aborted) return;
				const content = e.target?.result;
				if (typeof content === 'string') {

					const storeState = get(assistantConfigStore);
					const capabilities = storeState.systemCapabilities;
					const { parsedData, callbackData, validationLog, hasErrors } = validateImportedAssistant(
						content, capabilities, extractModelsFromConnectorData
					);

					// --- Validation Summary ---

					if (!hasErrors && parsedData && callbackData) {
						try {
							if (callbackData.prompt_filters != null) {
								await validatePromptFilters(parsedData.system_prompt || '', callbackData);
								if (editor.signal.aborted) return;
							}
							validationLog.push('ℹ️ Populating form fields...');

							// Populate basic fields
							form.name = parsedData.name || ''; // Keep original name for now, user can change
							form.description = parsedData.description || '';
							form.system_prompt = parsedData.system_prompt || '';
							keepTemplate();
							form.prompt_template = parsedData.prompt_template || '';
							form.RAG_Top_k = parsedData.RAG_Top_k ?? 3;

							// Populate selections from metadata
							form.temperature = callbackData.temperature ?? 'standard';
							form.attachmentLimit = callbackData.attachment_limit_bytes ? callbackData.attachment_limit_bytes / 1048576 : undefined;
							form.promptFilters = callbackData.prompt_filters ? JSON.parse(JSON.stringify(callbackData.prompt_filters)) : null;
							form.selectedPromptProcessor = callbackData.prompt_processor || (form.promptProcessors.length > 0 ? form.promptProcessors[0] : '');
							Object.assign(form, savedChoice(callbackData, storeState, true));
							form.visionEnabled = callbackData.capabilities?.vision === true;
							form.retrievedImages = callbackData.capabilities?.retrieved_images === true;
							form.citedDocuments = callbackData.capabilities?.cited_documents === true;
							form.fixedDocument = typeof callbackData.fixed_document === 'string' ? callbackData.fixed_document : '';
							form.selectedRagProcessor = callbackData.rag_processor || (form.ragProcessors.length > 0 ? form.ragProcessors[0] : '');

						// Populate RAG specific fields
						// FIX FOR ISSUE #96: Apply Load-Then-Select pattern for imports too
						if (isKbBasedRag(form.selectedRagProcessor)) {
							// Fetch KBs BEFORE setting selections
							if (!form.kbFetchAttempted) {
								await doFetchKnowledgeBases();
								if (editor.signal.aborted) return;
							}
							// NOW set selections when KB list is ready
							form.selectedKnowledgeBases = parsedData.RAG_collections?.split(',').filter(Boolean) || [];
						} else { // No RAG
							form.selectedKnowledgeBases = [];
						}
							validationLog.push('✅ Form fields populated successfully.');
							form.importError = ''; // Clear any previous error
							// Show success message briefly
							form.successMessage = $_('assistants.form.import.success', { default: 'Assistant data imported successfully! Please review and save.' });
							clearTimeout(importMessageTimer);
							importMessageTimer = setTimeout(() => { form.successMessage = ''; }, 5000);
						} catch (populationError) {
							if (editor.signal.aborted) return;
							validationLog.push(`❌ Error populating form: ${populationError instanceof Error ? populationError.message : 'Unknown population error'}`);
							form.importError = $_('assistants.form.import.populationError', { default: 'Error populating form from imported data. Check console.' });
						}
					} else {
						form.importError = $_('assistants.form.import.validationFailed', { default: 'Import validation failed. Form not populated. Check console for details.' });
					}
				} else {
					console.error('Failed to read file content as string.');
					form.importError = $_('assistants.form.import.readError', { default: 'Could not read file content.' });
					validationLog.push(`❌ ${form.importError}`);
				}
			};

			reader.onerror = (e) => {
				if (editor.signal.aborted) return;
				console.error('Error reading file:', e);
				form.importError = $_('assistants.form.import.fileReadError', { default: 'Error reading the selected file.' });
				validationLog.push(`❌ ${form.importError}`);
			};

			reader.readAsText(file);
		}

		// Clear the file input value so the same file can be selected again
		inputElement.value = '';
	}

</script>

<fieldset disabled={form.formLoading} aria-busy={form.formLoading} class="min-w-0 p-4 md:p-6 border rounded-md shadow-sm bg-white">

	<AssistantFormHeader
		formState={form.formState}
		assistantId={form.initialAssistantData?.id}
		importError={form.importError}
		onImportFile={handleFileSelect}
	/>

	{#if $assistantConfigStore.loading && !form.configInitialized}
		<p class="text-center text-gray-600 py-10">{$_('assistants.loadingConfig', { default: 'Loading configuration...' })}</p>
	{:else if $assistantConfigStore.error}
		<p class="text-center text-red-600 py-10">{$_('assistants.errorConfig', { default: 'Error loading configuration:' })} {$assistantConfigStore.error}</p>
	{:else if !form.configInitialized}
		<p class="text-center text-gray-600 py-10">{$_('assistants.initializingForm', { default: 'Initializing form...' })}</p>
	{:else}
		<span hidden data-aac-resource={assistant?.id ? "assistant" : "assistant-create"} data-aac-id={assistant?.id || ""} data-aac-tab={assistant?.id ? "edit" : ""}></span>
		<!-- Form starts here -->
		<form
			onsubmit={handleSubmit}
			class="space-y-6"
			id="assistant-form-main"
		>
			<div class="flex flex-col md:flex-row md:space-x-6">
				<!-- Left Column: Main Fields -->
				<div class="md:w-2/3 space-y-6">
					<AssistantNameField bind:value={form.name} formState={form.formState} oninput={() => handleFieldChange(form)} />

					<div>
						<label class="inline-flex items-center gap-2 text-sm font-medium text-gray-800">
							<input type="checkbox" bind:checked={form.enabled}
								disabled={!!form.initialAssistantData?.published}
								aria-describedby="assistant-availability-help"
								onchange={() => handleFieldChange(form)} />
							{$_('assistantAvailability.enabled')}
						</label>
						<p class="text-xs text-gray-600" id="assistant-availability-help">
							{form.initialAssistantData?.published ? $_('assistantAvailability.unpublish') : $_('assistantAvailability.help')}
						</p>
					</div>
					<AssistantDescriptionField
						bind:value={form.description}
						generationContext={{
							name: form.name,
							system_prompt: form.system_prompt,
							prompt_template: form.prompt_template,
							connector: form.selectedConnector,
							llm: form.selectedLlm,
							rag_processor: form.selectedRagProcessor
						}}
						oninput={() => handleFieldChange(form)}
					/>

				<AssistantPromptFields
					bind:systemPrompt={form.system_prompt}
					bind:promptTemplate={form.prompt_template}
					templateFixed={rubricTemplateFixed}
					suggestedTemplate={form.formState === 'create' || form.selectedRagProcessor !== savedSource ? suggestion : ''}
					missingContext={lacksContext(form.selectedPromptProcessor, form.selectedRagProcessor, form.prompt_template)}
					onTemplateEdited={keepTemplate}
					onUseSuggestion={() => {
						followStarter = true;
						handleFieldChange(form);
					}}
					ragPlaceholders={form.ragPlaceholders}
					selectedPromptProcessor={form.selectedPromptProcessor}
					formState={form.formState}
					oninput={() => handleFieldChange(form)}
					onTemplateApplied={() => {
						form.formDirty = true;
					}}
				/>

				<FixedDocument
					bind:value={form.fixedDocument}
					bind:found={form.fixedDocumentFound}
					assistantId={form.initialAssistantData?.id ?? null}
					savedValue={savedDocument}
					onchange={() => handleFieldChange(form)}
				/>

				{#if form.selectedPromptProcessor === 'simple_augment'}
					<PromptExample
						systemPrompt={form.system_prompt}
						promptTemplate={form.prompt_template}
						rag={form.selectedRagProcessor}
						document={form.fixedDocument && (form.fixedDocumentFound?.title || $_('fixedDocument.title'))}
					/>
				{/if}

				{#if showRubricSelector}
					<RubricSelector
						loadPage={doFetchRubricsList}
						rubrics={form.accessibleRubrics}
						loading={form.loadingRubrics}
						error={form.rubricError}
						bind:selectedRubricId={form.selectedRubricId}
						bind:rubricFormat={form.rubricFormat}
					/>
				{/if}
			</div>

			<!-- Right Column: Configuration -->
			<div class="md:w-1/3">
				<ConfigurationPanel
					bind:promptFilters={form.promptFilters}
					bind:systemPrompt={form.system_prompt}
					formState={form.formState}
					{availableModels}
					bind:isAdvancedMode={form.isAdvancedMode}
					promptProcessors={form.promptProcessors}
					connectorsList={form.connectorsList}
					ragProcessors={form.ragProcessors}
					bind:selectedPromptProcessor={form.selectedPromptProcessor}
					bind:modelRole={form.modelRole}
					bind:modelNotice={form.modelNotice}
					bind:selectedConnector={form.selectedConnector}
					bind:selectedLlm={form.selectedLlm}
					bind:temperature={form.temperature}
					bind:attachmentLimit={form.attachmentLimit}
					bind:selectedRagProcessor={form.selectedRagProcessor}
					bind:visionEnabled={form.visionEnabled}
					bind:retrievedImages={form.retrievedImages}
					bind:citedDocuments={form.citedDocuments}
					bind:RAG_Top_k={form.RAG_Top_k}
					ownedKnowledgeBases={form.ownedKnowledgeBases}
					sharedKnowledgeBases={form.sharedKnowledgeBases}
					bind:selectedKnowledgeBases={form.selectedKnowledgeBases}
					loadingKnowledgeBases={form.loadingKnowledgeBases}
					knowledgeBaseError={form.knowledgeBaseError}
					onchange={() => handleFieldChange(form)}
				/>
			</div>
			</div>

			<FormActions
				formState={form.formState}
				formLoading={form.formLoading}
				formError={unconfirmedSave ? $_('assistants.form.unconfirmedSave') : form.formError}
				successMessage={form.successMessage}
				oncancel={switchToViewMode}
			/>

		</form>
	{/if}
</fieldset>
