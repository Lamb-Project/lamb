import { describe, expect, it } from 'vitest';
import { savedChoice, roleChoice, providerChoices, modelChoices } from './logic/modelChoice.js';
import { validateImportedAssistant } from './logic/importAssistantValidator.js';
import { buildAssistantPayload } from './logic/assistantFormSubmit.js';

const capabilities = {
	connectors: {
		openai: { available_llms: ['general', 'retired'] },
		ollama: { available_llms: [] },
		oldProvider: { available_llms: ['retired'] },
		bypass: { available_llms: ['debug-bypass'] }
	},
	model_roles: {
		default: { connector: 'openai', llm: 'general' },
		fast: { connector: 'ollama', llm: 'tiny', uses_default: false }
	},
	enabled_text_models: { openai: ['general'], ollama: null }
};
const state = { systemCapabilities: capabilities, error: null, loading: false };
/** @param {ReturnType<typeof roleChoice>} choice */
const payload = (choice) => JSON.parse(buildAssistantPayload({
	name: 'Course', selectedPromptProcessor: 'simple_augment', selectedRagProcessor: 'no_rag',
	temperature: 'lowest', ...choice
}).metadata);

describe('The assistant model choice', () => {
	it.each(['default', 'fast'])('saves only the %s role and keeps the temperature preset', (role) => {
		const choice = roleChoice(role, state);
		const selection = payload(choice);
		expect(selection.model_role).toBe(role);
		expect(selection.temperature).toBe('lowest');
		expect(selection).not.toHaveProperty('connector');
		expect(selection).not.toHaveProperty('llm');
		expect(savedChoice(selection, state)).toEqual(choice);
	});
	it('keeps Fast even when it currently resolves to Default', () => {
		const caps = { ...capabilities, model_roles: { fast: { ...capabilities.model_roles.default, uses_default: true } } };
		const choice = savedChoice({ model_role: 'fast' }, { systemCapabilities: caps });
		expect(choice.selectedLlm).toBe('general');
		expect(payload(choice).model_role).toBe('fast');
	});
	it.each([
		{ connector: 'oldProvider', llm: 'retired' },
		{ connector: 'openai', llm: 'retired' }
	])('returns a disabled choice to Default on the next edit', (selection) => {
		const choice = savedChoice(selection, state);
		expect(choice.modelNotice).toBe('replaced');
		expect(choice.selectedLlm).toBe('general');
		expect(payload(choice).model_role).toBe('default');
	});
	it('preserves explicit choices during failed discovery or a missing catalog', () => {
		const choice = { connector: 'openai', llm: 'other' };
		for (const source of [{ ...state, error: 'offline' }, { ...state, loading: true }, {}]) {
			expect(payload(savedChoice(choice, source))).toMatchObject(choice);
		}
		expect(payload(savedChoice({ connector: 'ollama', llm: 'tiny' }, state))).toMatchObject({
			connector: 'ollama', llm: 'tiny'
		});
	});
	it('keeps enabled and special named choices when editing', () => {
		for (const choice of [
			{ connector: 'openai', llm: 'general' }, { connector: 'banana_img', llm: 'image' },
			{ connector: 'bypass', llm: 'debug-bypass' }
		]) {
			const stored = payload(savedChoice(choice, state));
			expect(stored).toMatchObject(choice);
			expect(stored).not.toHaveProperty('model_role');
		}
	});
	it('requires a new choice when importing a retired image assistant', () => {
		const choice = { connector: 'banana_img', llm: 'image' };
		expect(payload(savedChoice(choice, state, true))).toMatchObject(choice);
	});
	it('only offers enabled choices in Advanced mode', () => {
		expect(providerChoices(capabilities)).toEqual(['openai', 'ollama', 'bypass']);
		expect(modelChoices(capabilities, 'openai')).toEqual(['general']);
		expect(modelChoices(capabilities, 'oldProvider')).toEqual([]);
	});
	it.each([['fast', 'fast'], ['default', 'default'], [null, 'default']])(
		'imports role %s into the destination organization', (role, expected) => {
			const source = role ? { model_role: role } : { connector: 'openai', llm: 'general' };
			const data = JSON.stringify({ name: 'Course', system_prompt: 'Teach', api_callback: JSON.stringify(source) });
			const result = validateImportedAssistant(data, capabilities, () => []);
			expect(result.hasErrors).toBe(false);
			const choice = savedChoice(result.callbackData, state, true);
			expect(choice.modelNotice).toBe(role ? '' : 'imported');
			expect(payload(choice).model_role).toBe(expected);
		});
	it.each([{ model_role: 'other' }, { model_role: 'fast', llm: 'general' }])(
		'refuses malformed roles before populating the editor', (metadata) => {
			const data = JSON.stringify({ name: 'Course', system_prompt: 'Teach', metadata: JSON.stringify(metadata) });
			expect(validateImportedAssistant(data, capabilities, () => []).hasErrors).toBe(true);
		});
});
