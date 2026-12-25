import { describe, test, expect, vi, beforeEach } from 'vitest';

vi.mock('$lib/services/knowledgeBaseService', () => ({
	getUserKnowledgeBases: vi.fn(),
	getSharedKnowledgeBases: vi.fn()
}));

vi.mock('$lib/services/rubricService', () => ({
	fetchAccessibleRubrics: vi.fn()
}));

vi.mock('$lib/services/apiClient', () => ({
	apiJson: vi.fn()
}));

vi.mock('$lib/utils/ragProcessorHelpers.js', () => ({
	isKbBasedRag: (p) => ['simple_rag', 'context_aware_rag', 'hierarchical_rag'].includes(p),
	isSingleFileRag: (p) => p === 'single_file_rag',
	isRubricRag: (p) => p === 'rubric_rag'
}));

vi.mock('$lib/utils/assistantData', () => ({
	getAssistantMetadataObject: (data) => {
		if (!data) return {};
		if (typeof data.metadata === 'string') {
			try { return JSON.parse(data.metadata); } catch { return {}; }
		}
		return data.metadata || {};
	}
}));

import { fetchKnowledgeBases, fetchRubricsList, fetchUserFiles } from './logic/assistantFormFetchers.js';
import { getUserKnowledgeBases, getSharedKnowledgeBases } from '$lib/services/knowledgeBaseService';
import { fetchAccessibleRubrics } from '$lib/services/rubricService';
import { apiJson } from '$lib/services/apiClient';

function createMockForm(overrides = {}) {
	return {
		selectedRagProcessor: 'simple_rag',
		loadingKnowledgeBases: false,
		kbFetchAttempted: false,
		knowledgeBaseError: '',
		ownedKnowledgeBases: [],
		sharedKnowledgeBases: [],
		loadingRubrics: false,
		rubricsFetchAttempted: false,
		rubricError: '',
		accessibleRubrics: [],
		loadingFiles: false,
		filesFetchAttempted: false,
		fileError: '',
		userFiles: [],
		selectedFilePath: '',
		...overrides
	};
}

describe('fetchKnowledgeBases', () => {
	beforeEach(() => { vi.clearAllMocks(); });

	test('fetches and sorts owned + shared KBs', async () => {
		vi.mocked(getUserKnowledgeBases).mockResolvedValue([{ id: '2', name: 'Zeta' }, { id: '1', name: 'Alpha' }]);
		vi.mocked(getSharedKnowledgeBases).mockResolvedValue([{ id: '3', name: 'Beta' }]);
		const form = createMockForm();

		await fetchKnowledgeBases(form);

		expect(form.ownedKnowledgeBases).toEqual([{ id: '1', name: 'Alpha' }, { id: '2', name: 'Zeta' }]);
		expect(form.sharedKnowledgeBases).toEqual([{ id: '3', name: 'Beta' }]);
		expect(form.loadingKnowledgeBases).toBe(false);
		expect(form.kbFetchAttempted).toBe(true);
	});

	test.each(['success', 'failure'])('ignores a late KB %s after the editor closes', async status => {
		const controller = new AbortController();
		const owned = vi.mocked(getUserKnowledgeBases);
		if (status === 'failure') owned.mockRejectedValueOnce(new Error('Offline'));
		else owned.mockResolvedValueOnce([]);
		vi.mocked(getSharedKnowledgeBases).mockResolvedValueOnce([]);
		const form = createMockForm({ ownedKnowledgeBases: [{ name: 'Existing' }] });
		const result = fetchKnowledgeBases(form, controller.signal);
		expect(form.loadingKnowledgeBases).toBe(true);
		const snapshot = structuredClone(form);
		controller.abort();
		await result;
		expect(form).toEqual(snapshot);
	});

	test('guards against duplicate calls', async () => {
		const form = createMockForm({ kbFetchAttempted: true });
		await fetchKnowledgeBases(form);
		expect(getUserKnowledgeBases).not.toHaveBeenCalled();
	});

	test('handles errors gracefully', async () => {
		vi.mocked(getUserKnowledgeBases).mockRejectedValue(new Error('Network error'));
		vi.mocked(getSharedKnowledgeBases).mockResolvedValue([]);
		const form = createMockForm();

		await fetchKnowledgeBases(form);

		expect(form.knowledgeBaseError).toContain('Network error');
		expect(form.kbFetchAttempted).toBe(true);
	});
});

describe('fetchRubricsList', () => {
	beforeEach(() => { vi.clearAllMocks(); });

	test('fetches rubrics', async () => {
		vi.mocked(fetchAccessibleRubrics).mockResolvedValue({ rubrics: [{ rubric_id: 'r1', title: 'R1' }] });
		const form = createMockForm({ selectedRagProcessor: 'rubric_rag' });

		await fetchRubricsList(form);

		expect(form.accessibleRubrics).toEqual([{ rubric_id: 'r1', title: 'R1' }]);
		expect(form.loadingRubrics).toBe(false);
		expect(form.rubricsFetchAttempted).toBe(true);
	});

	test('discards late results for the earlier search even if the transport ignores abort', async () => {
		const form = createMockForm({ selectedRagProcessor: 'rubric_rag' });
		const old = new AbortController();
		let finish = (/** @type {any} */ _value) => {};
		vi.mocked(fetchAccessibleRubrics).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
			.mockResolvedValueOnce({ data: [{rubric_id:'new'}], pagination:{ total:1 } });
		const pending = fetchRubricsList(form, { search:'old', offset:0, signal:old.signal });
		old.abort();
		await fetchRubricsList(form, { search:'new', offset:0, selectedId:'saved' });
		finish({ data: [{rubric_id:'old'}], pagination:{ total:1 } });
		await pending;
		expect(form.accessibleRubrics).toEqual([{rubric_id:'new'}]);
		expect(form.loadingRubrics).toBe(false);
		expect(form.rubricError).toBe('');
	});

	test('treats a failed read as retryable and retains the choice outside this page', async () => {
		const form = createMockForm({ selectedRagProcessor: 'rubric_rag' });
		const query = { search:'literature', offset:20, selectedId:'saved' };
		vi.mocked(fetchAccessibleRubrics).mockRejectedValueOnce(new Error('Interrupted'))
			.mockResolvedValueOnce({ data:[], pagination:{ total:0 }, selected:{ rubric_id:'saved' } });
		await fetchRubricsList(form, query);
		expect(form.rubricError).toBe('Interrupted');
		expect(form.loadingRubrics).toBe(false);
		const result = await fetchRubricsList(form, query);
		expect(result.selected.rubric_id).toBe('saved');
		expect(form.rubricError).toBe('');
		expect(form.accessibleRubrics).toEqual([]);
	});
});

describe('fetchUserFiles', () => {
	beforeEach(() => { vi.clearAllMocks(); });

	test('fetches files', async () => {
		apiJson.mockResolvedValue([{ name: 'a.pdf', path: '/a.pdf' }]);
		const form = createMockForm({ selectedRagProcessor: 'single_file_rag' });

		await fetchUserFiles(form, {});

		expect(form.userFiles).toEqual([{ name: 'a.pdf', path: '/a.pdf' }]);
		expect(form.filesFetchAttempted).toBe(true);
	});

	test('uses a saved reference only when first opening an assistant', async () => {
		const assistant = { metadata: { file_path: '/old.txt' } };
		vi.mocked(apiJson).mockResolvedValue([
			{ name: 'old.txt', path: '/old.txt' }, { name: 'chosen.txt', path: '/chosen.txt' }
		]);
		const form = createMockForm({ selectedRagProcessor: 'single_file_rag' });
		await fetchUserFiles(form, { assistant });
		expect(form.selectedFilePath).toBe('/old.txt');

		form.selectedFilePath = '/chosen.txt';
		await fetchUserFiles(form, { assistant, force: true });
		expect(form.selectedFilePath).toBe('/chosen.txt');
	});

	test.each(['success', 'failure'])('ignores a late file list %s after the editor closes', async status => {
		const controller = new AbortController();
		if (status === 'failure') vi.mocked(apiJson).mockRejectedValueOnce(new Error('Offline'));
		else vi.mocked(apiJson).mockResolvedValueOnce([]);
		const form = createMockForm({ userFiles: [{ name: 'Existing' }] });
		const result = fetchUserFiles(form, { signal: controller.signal });
		expect(form.loadingFiles).toBe(true);
		const snapshot = structuredClone(form);
		controller.abort();
		await result;
		expect(form).toEqual(snapshot);
	});

	test('force flag bypasses filesFetchAttempted guard', async () => {
		apiJson.mockResolvedValue([]);
		const form = createMockForm({ filesFetchAttempted: true });

		await fetchUserFiles(form, { force: true });

		expect(apiJson).toHaveBeenCalled();
	});
});
