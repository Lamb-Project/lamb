// src/lib/components/assistants/assistantFormState.svelte.js
/**
 * Reactive state hook for AssistantForm.
 *
 * Encapsulates all $state variables and form manipulation methods
 * (reset, populate, revert, field change tracking) in a single composable unit.
 *
 * Usage:
 *   const form = createAssistantFormState();
 *   form.name;          // reactive read
 *   form.name = 'x';    // reactive write
 *   bind:value={form.name}  // works with Svelte 5 bindings
 *
 * Methods are pure functions that receive `form` as the first parameter.
 */

import { get } from 'svelte/store';
import { assistantConfigStore } from '$lib/stores/assistantConfigStore';
import { isKbBasedRag, isSingleFileRag, isRubricRag, normalizeRagProcessor } from '$lib/utils/ragProcessorHelpers.js';
import { loadRagPlaceholders } from './assistantFormUtils.svelte.js';
import { roleChoice, savedChoice } from './modelChoice.js';
import { getAssistantMetadataObject } from '$lib/utils/assistantData';

/**
 * Creates a reactive form state instance.
 * Each call returns a fresh isolated state object.
 */
export function createAssistantFormState() {
	let form = $state({
		// --- Form mode & initial data ---
		formState: /** @type {'edit' | 'create'} */ ('create'),
		/** @type {any | null} */
		initialAssistantData: null,

		// --- Form field state ---
		name: '',
		enabled: true,
		description: '',
		system_prompt: '',
		prompt_template: '',
		RAG_Top_k: 3,
		isAdvancedMode: false,
		/** @type {any} */
		promptFilters: null,
		temperature: 'standard',
		attachmentLimit: /** @type {number|undefined} */ (undefined),

		// --- Dynamic options (populated from config) ---
		promptProcessors: [],
		/** @type {string[]} */
		connectorsList: [],
		ragProcessors: [],

		// --- Selected values ---
		selectedPromptProcessor: '',
		modelRole: 'default',
		modelNotice: '',
		selectedConnector: '',
		selectedLlm: '',
		selectedRagProcessor: '',

		// --- Capabilities ---
		visionEnabled: false,

		// --- Knowledge Base state ---
		/** @type {any[]} */
		ownedKnowledgeBases: [],
		/** @type {any[]} */
		sharedKnowledgeBases: [],
		/** @type {string[]} */
		selectedKnowledgeBases: [],
		loadingKnowledgeBases: false,
		knowledgeBaseError: '',
		kbFetchAttempted: false,
		/** @type {string[] | null} */
		pendingKBSelections: null,

		// --- File state ---
		/** @type {Array<{name: string, path: string}>} */
		userFiles: [],
		selectedFilePath: '',
		loadingFiles: false,
		fileError: '',
		filesFetchAttempted: false,

		// --- Rubric state ---
		/** @type {Array<{rubric_id: string, title: string, description: string, is_mine: boolean, is_showcase: boolean, is_public: boolean}>} */
		accessibleRubrics: [],
		selectedRubricId: '',
		rubricFormat: 'markdown',
		loadingRubrics: false,
		rubricError: '',
		rubricsFetchAttempted: false,

		// --- UI / loading state ---
		formError: '',
		formLoading: false,
		configInitialized: false,
		successMessage: '',
		importError: '',
		formDirty: false,
		previousAssistantId: null,

		ragPlaceholders: [],

		// --- Derived ---
		get accessibleKnowledgeBases() {
			return [...this.ownedKnowledgeBases, ...this.sharedKnowledgeBases];
		}
	});

	return form;
}

/**
 * Mark form as dirty when user makes changes.
 * @param {ReturnType<typeof createAssistantFormState>} form
 */
export function handleFieldChange(form) {
	form.formDirty = true;
}

/**
 * Reset form fields to defaults (create mode).
 * @param {ReturnType<typeof createAssistantFormState>} form
 * @param {() => string[]} getAvailableModels - getter function (evaluated after connector is set)
 */
export function resetFormFieldsToDefaults(form, getAvailableModels) {
	form.enabled = true;
	form.promptFilters = null;
	form.temperature = 'standard';
	form.attachmentLimit = undefined;
	const defaults = get(assistantConfigStore).configDefaults?.config || {};
	form.system_prompt = defaults.system_prompt || '';
	form.prompt_template = defaults.prompt_template || '';
	form.RAG_Top_k = parseInt(defaults.RAG_Top_k || '3', 10) || 3;
	form.selectedPromptProcessor = defaults.prompt_processor || (form.promptProcessors.length > 0 ? form.promptProcessors[0] : '');
	Object.assign(form, roleChoice('default', get(assistantConfigStore)));
	let defaultRag = normalizeRagProcessor(defaults.rag_processor);
	form.selectedRagProcessor = defaultRag || (form.ragProcessors.length > 0 ? form.ragProcessors[0] : '');

	form.ragPlaceholders = loadRagPlaceholders(defaults);

	form.selectedKnowledgeBases = [];
	form.selectedFilePath = '';
	form.visionEnabled = false;
}

/**
 * Populate form fields from assistant data.
 * @param {ReturnType<typeof createAssistantFormState>} form
 * @param {any} data
 * @param {() => string[]} getAvailableModels - getter function (evaluated after connector is set)
 * @param {boolean} [preserveDescription]
 */
export function populateFormFields(form, data, getAvailableModels, preserveDescription = false) {
	if (!data) return;

	const metadata = getAssistantMetadataObject(data);
	form.temperature = metadata.temperature ?? 'standard';
	form.attachmentLimit = metadata.attachment_limit_bytes ? metadata.attachment_limit_bytes / 1048576 : undefined;
	form.promptFilters = metadata.prompt_filters ? JSON.parse(JSON.stringify(metadata.prompt_filters)) : null;

	form.enabled = data.enabled !== false;
	form.name = data.name?.replace(/^\d+_/, '') || '';
	if (!preserveDescription) {
		form.description = data.description || '';
	}
	form.system_prompt = data.system_prompt || '';
	form.prompt_template = data.prompt_template || '';
	form.RAG_Top_k = data.RAG_Top_k ?? 3;

	if (form.configInitialized) {
		form.selectedPromptProcessor = data.prompt_processor || metadata.prompt_processor || (form.promptProcessors.length > 0 ? form.promptProcessors[0] : '');
		Object.assign(form, savedChoice({
			...metadata,
			connector: metadata.connector || data.connector || '',
			llm: metadata.llm || data.llm || ''
		}, get(assistantConfigStore)));
		form.selectedRagProcessor = data.rag_processor || metadata.rag_processor || (form.ragProcessors.length > 0 ? form.ragProcessors[0] : '');

		const defaults = get(assistantConfigStore).configDefaults?.config || {};
		form.ragPlaceholders = loadRagPlaceholders(defaults);

		// Deferred selection for KBs
		if (isKbBasedRag(form.selectedRagProcessor)) {
			form.pendingKBSelections = data.RAG_collections?.split(',').filter(Boolean) || [];
		} else {
			form.pendingKBSelections = null;
		}

		// Rubric fields
		if (isRubricRag(form.selectedRagProcessor)) {
			try {
				form.selectedRubricId = metadata?.rubric_id || '';
				form.rubricFormat = metadata?.rubric_format || 'markdown';
			} catch (e) {
				console.warn('Failed to parse rubric metadata:', e);
				form.selectedRubricId = '';
				form.rubricFormat = 'markdown';
			}
		}

		// Vision capability
		try {
			form.visionEnabled = metadata?.capabilities?.vision || false;
		} catch (e) {
			console.warn('Failed to parse vision capability from metadata:', e);
			form.visionEnabled = false;
		}
	} else {
		console.warn('[populateFormFields] Config not initialized yet, skipping dropdown population');
	}
}

/**
 * Revert form fields to initial assistant data (cancel edits).
 * @param {ReturnType<typeof createAssistantFormState>} form
 * @param {() => string[]} getAvailableModels
 */
export function revertToInitial(form, getAvailableModels) {
	if (form.initialAssistantData) {
		populateFormFields(form, form.initialAssistantData, getAvailableModels, false);
	}
	form.formDirty = false;
	form.formError = '';
	form.successMessage = '';
}

/**
 * Bring back the saved document, Knowledge Bases or rubric after trying another source.
 * @param {ReturnType<typeof createAssistantFormState>} form
 */
export function restoreSavedSource(form) {
	const saved = form.initialAssistantData;
	const metadata = getAssistantMetadataObject(saved);
	if (isKbBasedRag(form.selectedRagProcessor) && !form.selectedKnowledgeBases.length) {
		form.pendingKBSelections = saved.RAG_collections?.split(',').filter(Boolean) || [];
	} else if (isSingleFileRag(form.selectedRagProcessor) && !form.selectedFilePath) {
		form.selectedFilePath = metadata.file_path || '';
	} else if (isRubricRag(form.selectedRagProcessor) && !form.selectedRubricId) {
		form.selectedRubricId = metadata.rubric_id || '';
		form.rubricFormat = metadata.rubric_format || 'markdown';
	}
}

/**
 * Clear RAG-dependent state when switching away from a RAG processor type.
 * @param {ReturnType<typeof createAssistantFormState>} form
 */
export function clearRagDependentState(form) {
	if (form.accessibleKnowledgeBases.length > 0 || form.selectedKnowledgeBases.length > 0 || form.knowledgeBaseError || form.kbFetchAttempted) {
		form.ownedKnowledgeBases = [];
		form.sharedKnowledgeBases = [];
		form.selectedKnowledgeBases = [];
		form.knowledgeBaseError = '';
		form.kbFetchAttempted = false;
	}

	if (!isSingleFileRag(form.selectedRagProcessor) && (form.selectedFilePath || form.userFiles.length > 0)) {
		form.selectedFilePath = '';
	}

	if (!isRubricRag(form.selectedRagProcessor) && (form.selectedRubricId || form.accessibleRubrics.length > 0)) {
		form.selectedRubricId = '';
		form.rubricFormat = 'markdown';
	}
}
