// Exercise the real defaults store, new draft, source selector and submit path together.
import { beforeEach, it, expect, vi } from 'vitest';
import { fireEvent, render, waitFor } from '@testing-library/svelte';
import { get } from 'svelte/store';
import { assistantConfigStore } from '$lib/stores/assistantConfigStore';
import { createAssistant } from '$lib/services/assistantService';
import AssistantForm from './AssistantForm.svelte';

vi.mock('$app/environment', () => ({ browser: true }));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => ({ base: '' }));
const getConfig = vi.hoisted(() => vi.fn());
vi.mock('axios', () => ({ default: { get: getConfig, isAxiosError: () => false } }));
vi.mock('$lib/i18n', async () => {
	const { readable } = await import('svelte/store');
	/** @param {string} key @param {{default?: string}} [opts] */
	const translation = (key, opts) => opts?.default || key;
	return { _: readable(translation), locale: readable('en') };
});
vi.mock('$lib/services/assistantService', () => ({
	createAssistant: vi.fn().mockResolvedValue({ assistant_id: 99 }),
	updateAssistant: vi.fn()
}));
vi.mock('$lib/services/knowledgeBaseService', () => ({
	getUserKnowledgeBases: vi.fn().mockResolvedValue([]),
	getSharedKnowledgeBases: vi.fn().mockResolvedValue([])
}));
vi.mock('$lib/services/rubricService', () => ({
	fetchAccessibleRubrics: vi.fn().mockResolvedValue({ rubrics: [] })
}));
vi.mock('$lib/services/apiClient', () => ({
	apiFetch: vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }),
	apiJson: vi.fn().mockResolvedValue([])
}));

const input = '{user_input}';
const file = 'File contents\n{context}\n\nQuestion\n{user_input}';
const passages = 'Passages from the knowledge base\n{context}\n\nQuestion\n{user_input}';
const templates = { no_rag: input, single_file_rag: file, simple_rag: passages, rubric_rag: input };
const starters = Object.fromEntries(
	Object.entries(templates).map(([keyword, en]) => [keyword, { keyword, templates: { en } }])
);

beforeEach(() => {
	assistantConfigStore.reset();
	localStorage.clear();
	window.LAMB_CONFIG = { api: { baseUrl: 'http://localhost:19099/creator' } };
	localStorage.setItem('userToken', 'synthetic-test-token');
	localStorage.setItem('userEmail', 'teacher@example.test');
});

/** @param {string} id */
function field(id) {
	const element = document.getElementById(id);
	if (!element) throw new Error('Missing form field ' + id);
	return element;
}

/**
 * @param {{ defaults?: unknown, organization?: object, suggestions?: object,
 *   assistant?: Record<string, unknown> | null }} [settings]
 */
async function openForm({
	defaults,
	organization = {},
	suggestions = starters,
	assistant = null
} = {}) {
	getConfig.mockImplementation(async (/** @type {string} */ url) => {
		if (url.endsWith('/assistant/capabilities'))
			return {
				data: {
					connectors: { openai: { available_llms: ['model'] } },
					prompt_processors: ['simple_augment'],
					rag_processors: Object.keys(templates),
					rag_prompt_starters: suggestions
				}
			};
		if (url.endsWith('/assistant/defaults')) return { data: organization };
		if (defaults === undefined) throw new Error('No static defaults');
		return { data: defaults };
	});
	render(AssistantForm, { props: { assistant } });
	await waitFor(() => {
		const state = get(assistantConfigStore);
		expect(state.loading).toBe(false);
		expect(state.configDefaults).toBeTruthy();
		expect(field('rag-processor')).toHaveValue('no_rag');
	});
	const select = (/** @type {string} */ value) =>
		fireEvent.change(field('rag-processor'), { target: { value } });
	return { system: field('system-prompt'), template: field('prompt_template'), select };
}

it.each([
	['missing', undefined],
	['HTML instead of JSON', '<html>Not found</html>'],
	[
		'malformed fields',
		{ config: { system_prompt: [], prompt_template: 17, rag_processor: [], prompt_processor: 5 } }
	],
	['template that loses the question', { config: { prompt_template: 'Only {context}' } }]
])('leaves instructions to the teacher with %s defaults', async (_, defaults) => {
	const { system, template, select } = await openForm({ defaults });
	expect(system).toHaveValue('');
	expect(template).toHaveValue(input);
	await fireEvent.input(system, { target: { value: 'Teach in short steps.' } });
	for (const [source, expected] of Object.entries(templates)) {
		await select(source);
		expect(template).toHaveValue(expected);
	}
	await select('no_rag');
	expect(template).toHaveValue(input);
	await fireEvent.input(field('assistant-name'), { target: { value: 'first_assistant' } });
	await fireEvent.submit(field('assistant-form-main'));
	await waitFor(() =>
		expect(createAssistant).toHaveBeenCalledWith(
			expect.objectContaining({ system_prompt: 'Teach in short steps.', prompt_template: input })
		)
	);
});

it('keeps a valid neutral template without starter metadata', async () => {
	const { template, select } = await openForm({ suggestions: {} });
	expect(template).toHaveValue(input);
	for (const source of ['single_file_rag', 'simple_rag']) {
		await select(source);
		expect(template).toHaveValue('{context}\n\n{user_input}');
	}
	await select('rubric_rag');
	expect(template).toHaveValue(input);
	await select('no_rag');
	expect(template).toHaveValue(input);
});

it.each(['', 'Our course {context} {user_input}'])(
	'honours the organization template %j',
	async (text) => {
		const { system, template, select } = await openForm({
			organization: { config: { system_prompt: 'School policy', prompt_template: text } }
		});
		await select('simple_rag');
		expect(system).toHaveValue('School policy');
		expect(template).toHaveValue(text);
	}
);

it('keeps a working site template even when the source changes', async () => {
	const config = { system_prompt: 'Site policy', prompt_template: 'Site {context} {user_input}' };
	const { system, template, select } = await openForm({ defaults: { config } });
	await select('single_file_rag');
	expect(system).toHaveValue(config.system_prompt);
	expect(template).toHaveValue(config.prompt_template);
});

it('falls back to the required placeholders when the only suggestion is unusable', async () => {
	const { select, template } = await openForm({
		suggestions: {
			no_rag: { keyword: 'no_rag', templates: { en: 'Read {context} for {user_input}' } },
			simple_rag: { keyword: 'simple_rag', templates: { en: 'Question {user_input}' } }
		}
	});
	expect(template).toHaveValue(input);
	await select('simple_rag');
	expect(template).toHaveValue('{context}\n\n{user_input}');
});

it('keeps a teacher edit across sources and restores it after rubric mode', async () => {
	const { template, select } = await openForm();
	const edit = 'Answer briefly. {context} {user_input}';
	await fireEvent.input(template, { target: { value: edit } });
	await select('single_file_rag');
	expect(template).toHaveValue(edit);
	await select('rubric_rag');
	expect(template).toHaveValue(input);
	expect(template).toHaveAttribute('readonly');
	await select('simple_rag');
	expect(template).toHaveValue(edit);
});

it('leaves saved instructions and templates alone', async () => {
	const { system, template } = await openForm({
		assistant: {
			id: 42,
			name: 'saved',
			description: 'Existing assistant',
			system_prompt: 'Existing instructions',
			prompt_template: 'Existing {user_input}',
			metadata: JSON.stringify({
				connector: 'openai',
				llm: 'model',
				prompt_processor: 'simple_augment',
				rag_processor: 'no_rag'
			})
		}
	});
	expect(system).toHaveValue('Existing instructions');
	expect(template).toHaveValue('Existing {user_input}');
});
