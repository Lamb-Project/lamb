// The Library document that an assistant always has, in the same form as its Knowledge Bases.
import { beforeEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { assistantConfigStore } from '$lib/stores/assistantConfigStore';
import { createAssistant, getFixedDocument, updateAssistant } from '$lib/services/assistantService';
import { getItems, getLibraries, uploadFile } from '$lib/services/libraryService';
import AssistantForm from './AssistantForm.svelte';
import FixedDocument from './components/FixedDocument.svelte';

vi.mock('$app/environment', () => ({ browser: true }));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => ({ base: '' }));
const getConfig = vi.hoisted(() => vi.fn());
vi.mock('axios', () => ({ default: { get: getConfig, isAxiosError: () => false } }));
vi.mock('$lib/i18n', async () => {
	const { readable } = await import('svelte/store');
	return { _: readable((/** @type {string} */ key) => key), locale: readable('en') };
});
vi.mock('$lib/services/assistantService', () => ({
	UnconfirmedAssistantSave: class extends Error {},
	createAssistant: vi.fn(),
	updateAssistant: vi.fn().mockResolvedValue({}),
	getFixedDocument: vi.fn()
}));
vi.mock('$lib/services/libraryService', () => ({ getItems: vi.fn(), getLibraries: vi.fn(), uploadFile: vi.fn() }));
vi.mock('$lib/services/knowledgeBaseService', () => ({
	getUserKnowledgeBases: vi.fn().mockResolvedValue([]),
	getSharedKnowledgeBases: vi.fn().mockResolvedValue([])
}));
vi.mock('$lib/services/rubricService', () => ({ fetchAccessibleRubrics: vi.fn().mockResolvedValue({ rubrics: [] }) }));
vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn(), apiJson: vi.fn() }));

/** @type {Record<string, string | null>} */
let problems = {};

beforeEach(() => {
	vi.clearAllMocks();
	problems = {};
	assistantConfigStore.reset();
	localStorage.clear();
	window.LAMB_CONFIG = { api: { baseUrl: 'http://localhost:19099/creator' } };
	localStorage.setItem('userToken', 'synthetic-test-token');
	getConfig.mockImplementation(async (/** @type {string} */ url) => ({
		data: url.endsWith('/assistant/capabilities')
			? { connectors: { openai: { available_llms: ['model'] } }, prompt_processors: ['simple_augment'], rag_processors: ['no_rag', 'context_aware_rag'] }
			: {}
	}));
	vi.mocked(getFixedDocument).mockImplementation(async (id) => ({
		item_id: id, title: problems[id] === 'missing' ? null : `Title of ${id}`, library_id: 'lib', library: 'Course',
		characters: 1200, limit: 300000, problem: problems[id] ?? null
	}));
	vi.mocked(getLibraries).mockResolvedValue(/** @type {any} */ ([{ id: 'lib', name: 'Course', is_owner: true }, { id: 'other', name: 'Shared', is_owner: false }]));
	vi.mocked(getItems).mockImplementation(async (library, params = {}) => /** @type {any} */ ({
		total: 3, items: params.offset ? [{ id: 'c', title: 'Third', status: 'ready' }] : [
			{ id: `${library}-a`, title: 'First', status: 'ready' }, { id: 'broken', title: 'Broken', status: 'failed' }]
	}));
});

const panel = () => within(screen.getByTestId('fixed-document'));
const button = (/** @type {string} */ name) => panel().getByRole('button', { name: `fixedDocument.${name}` });
const save = () => fireEvent.submit(/** @type {HTMLElement} */ (document.getElementById('assistant-form-main')));
const sent = () => JSON.parse(/** @type {any} */ (vi.mocked(updateAssistant).mock.lastCall?.[1]).metadata).fixed_document;

/** @param {string | null} fixed */
async function edit(fixed) {
	render(AssistantForm, { props: { assistant: {
		id: 42, name: '7_tutor', description: '', system_prompt: 'Be brief.', prompt_template: '{user_input}', RAG_collections: '', RAG_Top_k: 3,
		metadata: JSON.stringify({ connector: 'openai', llm: 'model', prompt_processor: 'simple_augment', rag_processor: 'no_rag', fixed_document: fixed })
	} } });
	await waitFor(() => expect(screen.getByTestId('fixed-document')).toBeInTheDocument());
}

it('keeps the saved document through an unrelated edit, even one that its owner cannot open now', async () => {
	problems.saved = 'missing';
	await edit('saved');
	await waitFor(() => expect(panel().getByText('fixedDocument.problem.missing')).toBeInTheDocument());
	expect(getFixedDocument).toHaveBeenCalledWith('saved', 42);
	await save();
	await waitFor(() => expect(updateAssistant).toHaveBeenCalled());
	expect(sent()).toBe('saved');
});

it('takes the document out', async () => {
	await edit('saved');
	await waitFor(() => expect(panel().getByText('Title of saved')).toBeInTheDocument());
	await fireEvent.click(button('remove'));
	expect(panel().getByText('fixedDocument.none')).toBeInTheDocument();
	await save();
	await waitFor(() => expect(updateAssistant).toHaveBeenCalled());
	expect(sent()).toBeNull();
});

it('offers every imported document of a library, and shows the choice in the example', async () => {
	await edit(null);
	await fireEvent.click(button('choose'));
	const list = await panel().findByLabelText(/fixedDocument.document/);
	expect([...list.querySelectorAll('option')].map((option) => option.textContent)).toEqual(['fixedDocument.pick', 'First', 'Third']);
	await fireEvent.change(panel().getByLabelText(/fixedDocument.library/), { target: { value: 'other' } });
	await waitFor(() => expect(getItems).toHaveBeenCalledWith('other', { limit: 100, offset: 0 }));
	// A colleague's shared library is not a place for this teacher's files.
	expect(panel().queryByLabelText(/fixedDocument.upload/)).toBeNull();
	await waitFor(() => expect(panel().getByLabelText(/fixedDocument.document/)).toBeEnabled());
	await fireEvent.change(panel().getByLabelText(/fixedDocument.document/), { target: { value: 'other-a' } });
	await waitFor(() => expect(panel().getByText('Title of other-a')).toBeInTheDocument());
	expect(getFixedDocument).toHaveBeenLastCalledWith('other-a', null);
	const example = screen.getByTestId('prompt-example');
	expect([...example.querySelectorAll('[data-message=system] [data-kind]')].map((piece) => piece.getAttribute('data-kind'))).toEqual(['teacher', 'document']);
	await save();
	await waitFor(() => expect(updateAssistant).toHaveBeenCalled());
	expect(sent()).toBe('other-a');
});

it('waits for the import of a new file before saving', async () => {
	vi.mocked(uploadFile).mockResolvedValue(/** @type {any} */ ({ item_id: 'new', status: 'processing' }));
	problems.new = 'processing';
	await edit(null);
	await fireEvent.click(button('choose'));
	const file = new File(['# Rules'], 'rules.md');
	await fireEvent.change(await panel().findByLabelText(/fixedDocument.upload/), { target: { files: [file] } });
	await waitFor(() => expect(panel().getByText('fixedDocument.problem.processing')).toBeInTheDocument());
	expect(uploadFile).toHaveBeenCalledWith('lib', file, { title: 'rules.md', pluginName: 'simple_import' });
	await save();
	expect(updateAssistant).not.toHaveBeenCalled();
	problems.new = null;
	await waitFor(() => expect(panel().getByText('fixedDocument.size')).toBeInTheDocument(), { timeout: 5000 });
	await save();
	await waitFor(() => expect(updateAssistant).toHaveBeenCalled());
	expect(sent()).toBe('new');
}, 10_000);

it('says when LAMB could not check it, and shows it without controls in Properties', async () => {
	vi.mocked(getFixedDocument).mockRejectedValueOnce(new Error('offline'));
	render(FixedDocument, { props: { value: 'saved', savedValue: 'saved', assistantId: 42, readonly: true } });
	await fireEvent.click(await panel().findByRole('button', { name: 'fixedDocument.retry' }));
	await waitFor(() => expect(panel().getByText('Title of saved')).toBeInTheDocument());
	expect(panel().queryAllByRole('button')).toEqual([]);
	expect(panel().queryByRole('link')).toBeNull();
});

it('explains an imported assistant whose document is not here, and saves it once another one is chosen', async () => {
	problems.elsewhere = 'missing';
	vi.mocked(createAssistant).mockResolvedValue(/** @type {any} */ ({ assistant_id: 7 }));
	const { container } = render(AssistantForm, { props: { assistant: null } });
	await waitFor(() => expect(screen.getByTestId('fixed-document')).toBeInTheDocument());
	const exported = new File([JSON.stringify({
		name: 'tutor', system_prompt: 'Be brief.', prompt_template: '{user_input}', RAG_collections: '', RAG_Top_k: 3,
		metadata: JSON.stringify({ connector: 'openai', llm: 'model', prompt_processor: 'simple_augment', rag_processor: 'no_rag', fixed_document: 'elsewhere' })
	})], 'tutor.json', { type: 'application/json' });
	await fireEvent.change(/** @type {HTMLElement} */ (container.querySelector('input[type=file][accept*=json]')), { target: { files: [exported] } });
	await waitFor(() => expect(panel().getByText('fixedDocument.problem.missing')).toBeInTheDocument());
	await save();
	expect(createAssistant).not.toHaveBeenCalled();
	await fireEvent.click(button('change'));
	await fireEvent.change(await panel().findByLabelText(/fixedDocument.document/), { target: { value: 'c' } });
	await waitFor(() => expect(panel().getByText('Title of c')).toBeInTheDocument());
	await save();
	await waitFor(() => expect(createAssistant).toHaveBeenCalled());
	expect(JSON.parse(/** @type {any} */ (vi.mocked(createAssistant).mock.lastCall?.[0]).metadata).fixed_document).toBe('c');
});
