import { describe, test, expect, vi } from 'vitest';

vi.mock('$lib/utils/ragProcessorHelpers.js', () => ({
	isKbBasedRag: (p) => ['simple_rag', 'context_aware_rag', 'hierarchical_rag'].includes(p),
	isSingleFileRag: (p) => p === 'single_file_rag',
	isRubricRag: (p) => p === 'rubric_rag'
}));

import { validateSubmission, buildAssistantPayload } from './logic/assistantFormSubmit.js';

describe('validateSubmission', () => {
	test('returns error when name is empty', () => {
		const result = validateSubmission({ name: '', selectedRagProcessor: 'no_rag', selectedRubricId: '' });
		expect(result).toContain('Name');
	});

	test('a rubric assistant has the input as its only template; one saved the earlier way keeps its own (#577)', () => {
		const rubric = { name: 'test', selectedRagProcessor: 'rubric_rag', selectedRubricId: '7', selectedPromptProcessor: 'simple_augment' };
		expect(validateSubmission({ ...rubric, prompt_template: '{user_input}' })).toBeNull();
		expect(validateSubmission({ ...rubric, prompt_template: '' })).toBeNull();
		expect(validateSubmission({ ...rubric, prompt_template: 'Rubric: {context} Submission: {user_input}' })).toContain('system prompt');
		const earlier = 'Rubric: {context} Submission: {user_input}';
		const saved = { prompt_template: earlier, metadata: JSON.stringify({ rag_processor: 'rubric_rag', rubric_id: '6' }), RAG_collections: '' };
		expect(validateSubmission({ ...rubric, formState: 'edit', initialAssistantData: saved, prompt_template: earlier })).toBeNull();
		expect(validateSubmission({ ...rubric, formState: 'edit', initialAssistantData: saved, prompt_template: earlier + ' Be kind.' })).toContain('system prompt');
	});

	test('returns error when rubric_rag selected without rubric', () => {
		const result = validateSubmission({ name: 'test', selectedRagProcessor: 'rubric_rag', selectedRubricId: '' });
		expect(result).toContain('rubric');
	});

	test('RAG configurations need their placeholders and sources (#335)', () => {
		const base = { name: 'test', selectedRubricId: '', selectedPromptProcessor: 'simple_augment' };
		const full = 'Context: {context}\n\nUser: {user_input}';
		expect(validateSubmission({ ...base, selectedRagProcessor: 'no_rag', prompt_template: '' })).toBeNull();
		expect(validateSubmission({ ...base, selectedRagProcessor: 'no_rag', prompt_template: 'Answer: {user_input}' })).toBeNull();
		expect(validateSubmission({ ...base, selectedRagProcessor: 'no_rag', prompt_template: 'Be kind.' })).toContain('{user_input}');
		expect(validateSubmission({ ...base, selectedRagProcessor: 'context_aware_rag', prompt_template: full, selectedKnowledgeBases: ['3'] })).toBeNull();
		expect(validateSubmission({ ...base, selectedRagProcessor: 'context_aware_rag', prompt_template: full, selectedKnowledgeBases: [] })).toContain('knowledge base');
		expect(validateSubmission({ ...base, selectedRagProcessor: 'context_aware_rag', prompt_template: 'User: {user_input}', selectedKnowledgeBases: ['3'] })).toContain('{context}');
		expect(validateSubmission({ ...base, selectedRagProcessor: 'context_aware_rag', prompt_template: '', selectedKnowledgeBases: ['3'], selectedPromptProcessor: 'custom' })).toBeNull();
	});

	test('an edit that keeps the stored configuration is not blocked (#335)', () => {
		const stored = { id: 5, prompt_template: '', RAG_collections: '',
			metadata: JSON.stringify({ prompt_processor: 'simple_augment', rag_processor: 'context_aware_rag', connector: 'openai', llm: 'm', file_path: '' }) };
		const form = { name: 'renamed', description: '', system_prompt: '', RAG_Top_k: 3, formState: 'edit', initialAssistantData: stored,
			selectedPromptProcessor: 'simple_augment', selectedConnector: 'openai', selectedLlm: 'm', selectedRagProcessor: 'context_aware_rag',
			prompt_template: '', selectedKnowledgeBases: [], selectedRubricId: '' };
		expect(validateSubmission(form)).toBeNull();
		expect(validateSubmission({ ...form, prompt_template: 'User: {user_input}' })).toContain('{context}');
	});

	test('returns null when valid', () => {
		const result = validateSubmission({ name: 'test', selectedRagProcessor: 'no_rag', selectedRubricId: '' });
		expect(result).toBeNull();
	});
});

describe('buildAssistantPayload', () => {
	test('preserves ordered filters and IDs when saving from basic mode', () => {
		const promptFilters = {version: 1, items: [
			{id: 'second', type: 'future', enabled: false, options: {preserve: true}},
			{id: 'first', type: 'random', enabled: true, target: 'system_prompt', run_on: 'conversation_start', options: {}}
		]};
		const payload = buildAssistantPayload({name: 'Renamed', selectedRagProcessor: 'no_rag', isAdvancedMode: false,
			promptFilters, system_prompt: '{{RANDOM:1-2}}', selectedKnowledgeBases: []});
		expect(JSON.parse(payload.metadata).prompt_filters).toEqual(promptFilters);
		expect(payload.system_prompt).toBe('{{RANDOM:1-2}}');
	});
	test('persists fractional MB as exact bytes and omits inherited limits', () => {
		const form = { name:'Notes', selectedRagProcessor: 'no_rag' };
		expect(JSON.parse(buildAssistantPayload(form).metadata)).not.toHaveProperty('attachment_limit_bytes');
		const saved = buildAssistantPayload({ ...form, attachmentLimit: 0.125 });
		expect(JSON.parse(saved.metadata).attachment_limit_bytes).toBe(131072);
	});

	test('builds payload with metadata', () => {
		const form = {
			name: ' test ',
			description: 'desc',
			system_prompt: 'sys',
			prompt_template: 'tmpl',
			RAG_Top_k: 3,
			selectedPromptProcessor: 'default_processor',
			selectedConnector: 'openai',
			selectedLlm: 'gpt-4',
			selectedRagProcessor: 'no_rag',
			visionEnabled: false,
			selectedKnowledgeBases: [],
			selectedRubricId: '',
			rubricFormat: 'markdown'
		};
		const payload = buildAssistantPayload(form);
		expect(payload.name).toBe('test');
		expect(JSON.parse(payload.metadata).connector).toBe('openai');
	});

	test('includes rubric fields when rubric_rag is selected', () => {
		const form = {
			name: 'test',
			description: '',
			system_prompt: '',
			prompt_template: '',
			RAG_Top_k: 3,
			selectedPromptProcessor: 'default',
			selectedConnector: 'openai',
			selectedLlm: 'gpt-4',
			selectedRagProcessor: 'rubric_rag',
			visionEnabled: false,
			selectedKnowledgeBases: [],
			selectedRubricId: 'rubric-123',
			rubricFormat: 'json'
		};
		const payload = buildAssistantPayload(form);
		const metadata = JSON.parse(payload.metadata);
		expect(metadata.rubric_id).toBe('rubric-123');
		expect(metadata.rubric_format).toBe('json');
	});

	test('includes KB collections when kb-based RAG is selected', () => {
		const form = {
			name: 'test',
			description: '',
			system_prompt: '',
			prompt_template: '',
			RAG_Top_k: 5,
			selectedPromptProcessor: 'default',
			selectedConnector: 'openai',
			selectedLlm: 'gpt-4',
			selectedRagProcessor: 'context_aware_rag',
			visionEnabled: true,
			selectedKnowledgeBases: ['kb1', 'kb2'],
			selectedRubricId: '',
			rubricFormat: 'markdown'
		};
		const payload = buildAssistantPayload(form);
		expect(payload.RAG_collections).toBe('kb1,kb2');
		expect(payload.RAG_Top_k).toBe(5);
		const metadata = JSON.parse(payload.metadata);
		expect(metadata.capabilities.vision).toBe(true);
	});

	test('keeps the choice to open citations on a text-only assistant', () => {
		const form = { name: 'test', selectedRagProcessor: 'context_aware_rag', selectedKnowledgeBases: ['kb1'] };
		/** @param {Record<string, unknown>} values */
		const options = (values) => JSON.parse(buildAssistantPayload(values).metadata).capabilities;
		expect(options(form).cited_documents).toBe(false);
		expect(options({ ...form, citedDocuments: true }).cited_documents).toBe(true);
		expect(options({ ...form, citedDocuments: true, selectedRagProcessor: 'no_rag' }).cited_documents).toBe(false);
	});

	test.each([
		[{}, true],
		[{ visionEnabled: false }, false],
		[{ selectedRagProcessor: 'no_rag' }, false],
		[{ retrievedImages: undefined }, false]
	])('sends the figures only with vision and Knowledge Bases: %j', (change, expected) => {
		const form = { name: 'test', selectedRagProcessor: 'context_aware_rag', selectedKnowledgeBases: ['kb1'],
			visionEnabled: true, retrievedImages: true, ...change };
		expect(JSON.parse(buildAssistantPayload(form).metadata).capabilities.retrieved_images).toBe(expected);
	});
});
