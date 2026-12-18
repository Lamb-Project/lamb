import { activeToken, activeEmail } from '$lib/session/team';
import { writable } from 'svelte/store';
import { browser } from '$app/environment';
import { getApiUrl } from '$lib/config';
import axios from 'axios';
import { reconcileModelDefaults } from '$lib/utils/assistantModelConfig.js';

/**
 * @typedef {Object} SystemCapabilities
 * @property {string[]} [prompt_processors]
 * @property {Object.<string, any>} [connectors]
 * @property {Record<string, {connector: string, llm: string, uses_default?: boolean} | null>} [model_roles]
 * @property {Record<string, string[] | null>} [enabled_text_models]
 * @property {string[]} [rag_processors]
 * @property {import('$lib/components/assistants/logic/promptStarters').Starters} [rag_prompt_starters]
 */

/**
 * @typedef {Object} ConfigDefaults
 * @property {{system_prompt?: string, prompt_template?: string, prompt_processor?: string, connector?: string, llm?: string, rag_processor?: string, RAG_Top_k?: string, rag_placeholders?: string[]}} [config]
 */

/**
 * @typedef {Object} AssistantConfigState
 * @property {SystemCapabilities | null} systemCapabilities
 * @property {ConfigDefaults | null} configDefaults
 * @property {boolean} loading
 * @property {string | null} error
 * @property {number | null} lastLoadedTimestamp // Restore timestamp
 */

// Cache constants - keys are made user-aware via helper function
const CAPABILITIES_CACHE_PREFIX = 'lamb_assistant_capabilities';
const DEFAULTS_CACHE_PREFIX = 'lamb_assistant_defaults';
const CACHE_DURATION_MS = 60 * 60 * 1000; // Cache for 1 hour

/**
 * Get user-scoped cache key to prevent cross-user cache pollution.
 * Falls back to base key if no user email is available.
 * @param {string} prefix
 * @returns {string}
 */
function getUserScopedCacheKey(prefix) {
	if (!browser) return prefix;
	const email = activeEmail();
	// Never rehydrate the old sample instructions from a previous defaults cache.
	const version = prefix === DEFAULTS_CACHE_PREFIX ? 'v3' : 'v2';
	return `${prefix}_${version}_${getApiUrl('')}_${email || ''}`;
}

/** @type {AssistantConfigState} */
const initialState = {
	systemCapabilities: null,
	configDefaults: null,
	loading: false,
	error: null,
	lastLoadedTimestamp: null // Restore timestamp
};

/** @returns {ConfigDefaults} */
function getFallbackDefaults() {
	return {
		config: {
			system_prompt: '',
			// No prompt_template key. A new draft follows the selected source's
			// starter, while an explicit empty organization template stays empty.
			prompt_processor: 'simple_augment',
			connector: 'openai',
			llm: 'gpt-4o-mini',
			rag_processor: 'no_rag',
			RAG_Top_k: '3',
			rag_placeholders: ['--- {context} --- ', '--- {user_input} ---']
		}
	};
}

// Helper to get fallback capabilities when API is unreachable.
// Returns empty connectors to avoid showing models the org hasn't enabled.
/** @returns {SystemCapabilities} */
function getFallbackCapabilities() {
	console.warn('Using fallback capabilities (no models - org-specific models could not be loaded)');
	/** @type {SystemCapabilities} */
	const capabilities = {
		prompt_processors: ['simple_augment'],
		connectors: {},
		rag_processors: ['no_rag', 'simple_rag', 'context_aware_rag', 'single_file_rag']
	};
	return capabilities;
}

// Restore caching helpers
/**
 * @param {unknown} value
 * @returns {boolean}
 */
function isPlainObject(value) {
	return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isAuthenticationError(error) {
	return [401, 403].includes(error?.response?.status);
}

async function fetchSystemCapabilities() {
	try {
		const capabilitiesUrl = getApiUrl('/assistant/capabilities');
		console.log(`assistantConfigStore: Fetching capabilities from: ${capabilitiesUrl}`);

		const token = browser ? activeToken() : null;
		const headers = token ? { Authorization: `Bearer ${token}` } : {};

		const capsResponse = await axios.get(capabilitiesUrl, { headers });
		const capabilities = capsResponse.data;
		console.log('Fetched Capabilities (raw):', capabilities);
		return capabilities;
	} catch (error) {
		if (isAuthenticationError(error)) throw error;
		console.error('Error fetching system capabilities:', error);
		// Return empty capabilities - never hardcode models that bypass org restrictions
		return getFallbackCapabilities();
	}
}

async function fetchStaticDefaults() {
	try {
		const defaultsUrl = getApiUrl('').replace(/\/creator\/$/, '/static/json/defaults.json');
		console.log(`assistantConfigStore: Fetching defaults from: ${defaultsUrl}`);

		const defaultsResponse = await axios.get(defaultsUrl);
		const payload = defaultsResponse.data;
		console.log('Fetched static defaults:', payload);
		if (isPlainObject(payload?.config)) {
			return { ...payload.config };
		}
		return { ...getFallbackDefaults().config };
	} catch (error) {
		console.error('Error fetching defaults.json:', error);
		return { ...getFallbackDefaults().config };
	}
}

async function fetchOrganizationDefaults() {
	if (!browser) return null;

	const token = activeToken();
	if (!token) {
		console.warn(
			'assistantConfigStore: No auth token found; skipping organization defaults fetch.'
		);
		return null;
	}

	try {
		const defaultsUrl = getApiUrl('/assistant/defaults');
		console.log(`assistantConfigStore: Fetching organization defaults from: ${defaultsUrl}`);
		const response = await axios.get(defaultsUrl, {
			headers: { Authorization: `Bearer ${token}` }
		});
		const data = response.data;
		if (isPlainObject(data?.config)) {
			return { ...data.config };
		}
		if (isPlainObject(data)) {
			return { ...data };
		}
		console.warn(
			'assistantConfigStore: Organization defaults response was not an object; ignoring.'
		);
		return null;
	} catch (error) {
		if (isAuthenticationError(error)) throw error;
		if (axios.isAxiosError?.(error)) {
			if (error.response?.status === 404) {
				console.info('assistantConfigStore: No organization defaults configured yet.');
			} else {
				console.error(
					'Error fetching organization defaults:',
					error.response?.data || error.message
				);
			}
		} else {
			console.error('Error fetching organization defaults:', error);
		}
		return null;
	}
}

/**
 * @param {string} key
 * @returns {any | null}
 */
function getCachedData(key) {
	if (!browser) return null;
	const item = localStorage.getItem(key);
	if (!item) return null;
	try {
		const data = JSON.parse(item);
		if (Date.now() - data.timestamp < CACHE_DURATION_MS) {
			return data.value;
		}
	} catch (error) {
		console.error(`Error reading cache for ${key}:`, error);
	}
	localStorage.removeItem(key);
	return null;
}

/**
 * @param {string} key
 * @param {any} value
 */
function setCachedData(key, value) {
	if (!browser) return;
	try {
		const data = { value, timestamp: Date.now() };
		localStorage.setItem(key, JSON.stringify(data));
	} catch (error) {
		console.error(`Error setting cache for ${key}:`, error);
	}
}

function createAssistantConfigStore() {
	const { subscribe, set, update } = writable(initialState);

	async function loadConfig() {
		console.log('assistantConfigStore: loadConfig called (with caching).');
		if (!browser) {
			console.warn(
				'assistantConfigStore: Running in non-browser context, using fallback configuration.'
			);
			set({
				systemCapabilities: getFallbackCapabilities(),
				configDefaults: getFallbackDefaults(),
				loading: false,
				error: null,
				lastLoadedTimestamp: Date.now()
			});
			return;
		}

		let isLoading = false;
		update((s) => {
			isLoading = s.loading;
			return s;
		});
		if (isLoading) {
			console.log('assistantConfigStore: Config load already in progress...');
			return;
		}

		const capsCacheKey = getUserScopedCacheKey(CAPABILITIES_CACHE_PREFIX);
		const defaultsCacheKey = getUserScopedCacheKey(DEFAULTS_CACHE_PREFIX);

		console.log('assistantConfigStore: Checking cache...');
		let cachedCapabilities = getCachedData(capsCacheKey);
		let cachedDefaults = getCachedData(defaultsCacheKey);

		if (cachedCapabilities || cachedDefaults) {
			// Show cached data immediately while we re-fetch
			set({
				systemCapabilities: cachedCapabilities || null,
				configDefaults: cachedDefaults || null,
				loading: true,
				error: null,
				lastLoadedTimestamp: Date.now()
			});
		} else {
			update((s) => ({ ...s, loading: true, error: null }));
		}

		console.log('assistantConfigStore: Fetching latest configuration...');

		try {
			// Always fetch fresh capabilities to respect org model changes
			const capabilities = await fetchSystemCapabilities();
			setCachedData(capsCacheKey, capabilities);

			const staticConfig = await fetchStaticDefaults();
			const organizationOverrides = await fetchOrganizationDefaults();
			const mergedConfig = {
				...staticConfig,
				...(organizationOverrides || {})
			};
			// A partial or malformed configuration must still open a working editor.
			if (typeof mergedConfig.system_prompt !== 'string') mergedConfig.system_prompt = '';
			if (typeof mergedConfig.prompt_template !== 'string') delete mergedConfig.prompt_template;
			if (typeof mergedConfig.rag_processor !== 'string' || !mergedConfig.rag_processor.trim()) {
				mergedConfig.rag_processor = 'no_rag';
			}
			if (typeof mergedConfig.prompt_processor !== 'string' || !mergedConfig.prompt_processor.trim()) {
				mergedConfig.prompt_processor = 'simple_augment';
			}
			// The bundled processor cannot use a nonempty static template that drops
			// the question. Leave explicit organization policy and custom processors alone.
			if (mergedConfig.prompt_processor === 'simple_augment' &&
				typeof organizationOverrides?.prompt_template !== 'string' &&
				mergedConfig.prompt_template?.trim() && !mergedConfig.prompt_template.includes('{user_input}')) {
				delete mergedConfig.prompt_template;
			}
			const defaults = { config: reconcileModelDefaults(mergedConfig, capabilities) };
			setCachedData(defaultsCacheKey, defaults);

			set({
				systemCapabilities: capabilities,
				configDefaults: defaults,
				loading: false,
				error: null,
				lastLoadedTimestamp: Date.now()
			});
		} catch (err) {
			if (isAuthenticationError(err)) {
				localStorage.removeItem(capsCacheKey);
				localStorage.removeItem(defaultsCacheKey);
				set({ systemCapabilities: getFallbackCapabilities(),
					configDefaults: { config: reconcileModelDefaults({}, {}) }, loading: false,
					error: 'Authentication failed. Sign in again to load your organization models.',
					lastLoadedTimestamp: null });
				return;
			}
			console.error('Error in loadConfig process:', err);
			set({
				systemCapabilities: cachedCapabilities || getFallbackCapabilities(),
				configDefaults: cachedDefaults || getFallbackDefaults(),
				loading: false,
				error: err instanceof Error ? err.message : 'Failed to load assistant configuration',
				lastLoadedTimestamp: Date.now()
			});
		}
	}

	return {
		subscribe,
		loadConfig,
		reset: () => {
			console.log('assistantConfigStore: Resetting store to initial state.');
			set(initialState);
		},
		clearCache: () => {
			console.log('assistantConfigStore: Clearing cached capabilities and defaults.');
			if (browser) {
				// Clear all user-scoped and legacy cache keys during session replacement.
				const keysToRemove = [];
				for (let index = 0; index < localStorage.length; index += 1) {
					const key = localStorage.key(index);
					if (
						key &&
						(key.startsWith(CAPABILITIES_CACHE_PREFIX) ||
							key.startsWith(DEFAULTS_CACHE_PREFIX))
					) {
						keysToRemove.push(key);
					}
				}
				keysToRemove.forEach((key) => localStorage.removeItem(key));
			}
			set(initialState);
		}
	};
}

export const assistantConfigStore = createAssistantConfigStore();
