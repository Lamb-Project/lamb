// A teacher adds or changes the source of an assistant that is already saved.
import { beforeEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { assistantConfigStore } from '$lib/stores/assistantConfigStore';
import { createAssistant, updateAssistant } from '$lib/services/assistantService';
import { apiJson } from '$lib/services/apiClient';
import { getUserKnowledgeBases } from '$lib/services/knowledgeBaseService';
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
	UnconfirmedAssistantSave: class extends Error {},
	createAssistant: vi.fn(),
	updateAssistant: vi.fn().mockResolvedValue({})
}));
vi.mock('$lib/services/knowledgeBaseService', () => ({
	getUserKnowledgeBases: vi.fn().mockResolvedValue([]),
	getSharedKnowledgeBases: vi.fn().mockResolvedValue([])
}));
vi.mock('$lib/services/rubricService', () => ({
	fetchAccessibleRubrics: vi.fn().mockResolvedValue({ rubrics: [] })
}));
vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn(), apiJson: vi.fn() }));

const input = '{user_input}';
const fileTemplate = 'File contents\n{context}\n\nQuestion\n{user_input}';
const passages = 'Passages\n{context}\n\nQuestion\n{user_input}';
const notes = { name: 'notes.md', path: '7/notes.md' };
const templates = { no_rag: input, single_file_rag: fileTemplate, context_aware_rag: passages, rubric_rag: input };
const starters = Object.fromEntries(
	Object.entries(templates).map(([keyword, en]) => [keyword, { keyword, templates: { en } }])
);

beforeEach(() => {
	vi.clearAllMocks();
	assistantConfigStore.reset();
	localStorage.clear();
	window.LAMB_CONFIG = { api: { baseUrl: 'http://localhost:19099/creator' } };
	localStorage.setItem('userToken', 'synthetic-test-token');
	localStorage.setItem('userEmail', 'teacher@example.test');
	vi.mocked(apiJson).mockResolvedValue([notes]);
	vi.mocked(getUserKnowledgeBases).mockResolvedValue(/** @type {any} */ ([{ id: 'kb1', name: 'Course' }]));
	getConfig.mockImplementation(async (/** @type {string} */ url) => ({
		data: url.endsWith('/assistant/capabilities')
			? {
					connectors: { openai: { available_llms: ['model'] } },
					prompt_processors: ['simple_augment'],
					rag_processors: Object.keys(templates),
					rag_prompt_starters: starters
				}
			: {}
	}));
});

/** @param {string} id */
const field = (id) => /** @type {HTMLInputElement} */ (document.getElementById(id));
/** @param {string} value */
const choose = (value) => fireEvent.change(field('rag-processor'), { target: { value } });
const save = () => fireEvent.submit(field('assistant-form-main'));
const saved = () => {
	const [id, body] = vi.mocked(updateAssistant).mock.calls[0];
	return { id, ...body, metadata: JSON.parse(/** @type {any} */ (body).metadata) };
};

/** @param {{ template?: string, source?: string, collections?: string, extra?: object }} [settings] */
async function edit({ template = input, source = 'no_rag', collections = '', extra = {} } = {}) {
	render(AssistantForm, {
		props: {
			assistant: {
				id: 42, name: '7_tutor', description: 'Loops', system_prompt: 'Teach in short steps.',
				prompt_template: template, RAG_collections: collections, RAG_Top_k: 3,
				metadata: JSON.stringify({
					connector: 'openai', llm: 'model', prompt_processor: 'simple_augment', rag_processor: source, ...extra
				})
			}
		}
	});
	await waitFor(() => expect(field('rag-processor')).toHaveValue(source));
}

it('adds a document to the same assistant and saves a template that uses it', async () => {
	await edit();
	expect(field('rag-processor')).toBeEnabled();
	await choose('single_file_rag');
	expect(field('prompt_template')).toHaveValue(fileTemplate);
	await fireEvent.click(await screen.findByLabelText('notes.md'));
	await save();
	await waitFor(() => expect(updateAssistant).toHaveBeenCalledOnce());
	expect(saved()).toMatchObject({
		id: 42, name: 'tutor', system_prompt: 'Teach in short steps.', prompt_template: fileTemplate,
		metadata: { rag_processor: 'single_file_rag', file_path: notes.path }
	});
	expect(createAssistant).not.toHaveBeenCalled();
});

it('keeps the teacher\'s own template and offers the missing place in one click', async () => {
	const own = 'Answer in Catalan: {user_input}';
	await edit({ template: own });
	expect(screen.queryByTestId('missing-context')).toBeNull();
	await choose('single_file_rag');
	expect(field('prompt_template')).toHaveValue(own);
	await fireEvent.click(await screen.findByLabelText('notes.md'));
	await save();
	expect(updateAssistant).not.toHaveBeenCalled();
	await fireEvent.click(screen.getByText('Add {slot} to the template'));
	expect(field('prompt_template')).toHaveValue('{context}\n\n' + own);
	expect(screen.queryByTestId('missing-context')).toBeNull();
	await save();
	await waitFor(() => expect(updateAssistant).toHaveBeenCalledOnce());
	expect(saved().prompt_template).toBe('{context}\n\n' + own);
});

it('refuses to save a document source without a document', async () => {
	await edit();
	await choose('single_file_rag');
	await screen.findByLabelText('notes.md');
	await save();
	expect(updateAssistant).not.toHaveBeenCalled();
	expect(screen.getByRole('alert')).toHaveTextContent('Single file RAG needs a file.');
});

it('brings back the saved document and template after trying other sources', async () => {
	await edit({ template: fileTemplate, source: 'single_file_rag', extra: { file_path: notes.path } });
	await waitFor(() => expect(screen.getByLabelText('notes.md')).toBeChecked());
	for (const [source, expected] of [['no_rag', input], ['rubric_rag', input], ['context_aware_rag', passages]]) {
		await choose(source);
		expect(field('prompt_template')).toHaveValue(expected);
	}
	await choose('single_file_rag');
	expect(field('prompt_template')).toHaveValue(fileTemplate);
	await waitFor(() => expect(screen.getByLabelText('notes.md')).toBeChecked());
});

it('brings back the saved Knowledge Bases after trying no source', async () => {
	await edit({ template: passages, source: 'context_aware_rag', collections: 'kb1' });
	await waitFor(() => expect(screen.getByRole('checkbox', { name: /Course/ })).toBeChecked());
	await choose('no_rag');
	await choose('context_aware_rag');
	await waitFor(() => expect(screen.getByRole('checkbox', { name: /Course/ })).toBeChecked());
	await save();
	await waitFor(() => expect(updateAssistant).toHaveBeenCalledOnce());
	expect(saved()).toMatchObject({ RAG_collections: 'kb1', prompt_template: passages });
});

it('shows and keeps a saved source that this server no longer offers', async () => {
	await edit({ template: passages, source: 'hierarchical_rag', collections: 'kb1' });
	expect(/** @type {any} */ (field('rag-processor')).selectedOptions[0].textContent).toContain('hierarchical_rag');
	await fireEvent.input(field('system-prompt'), { target: { value: 'Teach with examples.' } });
	await waitFor(() => expect(screen.getByRole('checkbox', { name: /Course/ })).toBeChecked());
	await save();
	await waitFor(() => expect(updateAssistant).toHaveBeenCalledOnce());
	expect(saved()).toMatchObject({ RAG_collections: 'kb1', metadata: { rag_processor: 'hierarchical_rag' } });
});
