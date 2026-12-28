// The server distinguishes saved policy from the result of live model discovery.
// A temporary connection failure cannot retire an assistant's named preference.
import { extractModelsFromConnectorData } from './assistantFormUtils.svelte.js';

/** @param {string} connector */
function special(connector) {
	return connector === 'bypass';
}

/** @param {any} capabilities */
export function providerChoices(capabilities) {
	const policy = capabilities?.enabled_text_models;
	return Object.keys(capabilities?.connectors || {}).filter((key) =>
		!policy || special(key) || Object.hasOwn(policy, key));
}

/** @param {any} capabilities @param {string} connector */
export function modelChoices(capabilities, connector) {
	const discovered = extractModelsFromConnectorData(capabilities?.connectors?.[connector]);
	const policy = capabilities?.enabled_text_models;
	if (policy && !special(connector) && !Object.hasOwn(policy, connector)) return [];
	const allowed = policy?.[connector];
	return Array.isArray(allowed) ? discovered.filter((name) => allowed.includes(name)) : discovered;
}

/**
 * The enabled models of the organization, for the list of the custom model.
 * @param {any} capabilities
 */
export function customChoices(capabilities) {
	return providerChoices(capabilities)
		.filter((connector) => !special(connector))
		.map((connector) => ({ connector, models: modelChoices(capabilities, connector) }))
		.filter(({ models }) => models.length > 0);
}

/** @param {string} role @param {any} state */
export function roleChoice(role, state) {
	const choices = state.systemCapabilities?.model_roles;
	const target = choices ? choices[role] : state.configDefaults?.config;
	return {
		modelRole: role, modelNotice: '',
		selectedConnector: target?.connector || '',
		selectedLlm: target?.llm || ''
	};
}

/** @param {any} metadata @param {any} state @param {boolean} [importing] */
export function savedChoice(metadata, state, importing = false) {
	// An old image assistant needs an explicit replacement, even on import.
	if (metadata.connector === 'banana_img') {
		return { modelRole: 'named', modelNotice: '', selectedConnector: metadata.connector, selectedLlm: metadata.llm || '' };
	}
	if (metadata.model_role === 'default' || metadata.model_role === 'fast') {
		return roleChoice(metadata.model_role, state);
	}
	const { connector = '', llm = '' } = metadata;
	const initial = roleChoice('default', state);
	if (!connector && !llm) return initial;
	if (importing) return { ...initial, modelNotice: 'imported' };
	const policy = state.systemCapabilities?.enabled_text_models;
	if (!state.error && !state.loading && policy && !special(connector)) {
		const allowed = policy[connector];
		if (!Object.hasOwn(policy, connector) || (Array.isArray(allowed) && !allowed.includes(llm))) {
			return { ...initial, modelNotice: 'replaced' };
		}
	}
	return { modelRole: 'named', modelNotice: '', selectedConnector: connector, selectedLlm: llm };
}

/** @param {Record<string, any>} form */
export function modelSelection(form) {
	return form.modelRole === 'default' || form.modelRole === 'fast'
		? { model_role: form.modelRole }
		: { connector: form.selectedConnector, llm: form.selectedLlm };
}
