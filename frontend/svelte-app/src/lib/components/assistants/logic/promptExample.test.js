import { expect, it } from 'vitest';
import { promptExample } from './promptExample.js';

const settings = { systemPrompt: 'Be brief.', promptTemplate: '', rag: 'no_rag', document: '', question: 'All {context} fly.' };
/** @param {Partial<typeof settings>} changes */
const kinds = (changes) => {
	const { system, user } = promptExample({ ...settings, ...changes });
	return [system.map((piece) => piece.kind), user.map((piece) => piece.kind)];
};
const search = { rag: 'context_aware_rag', promptTemplate: 'Passages: {context}\n{user_input}\nAsk for a counterexample.' };

it('shows each source once, where the model receives it', () => {
	expect(kinds({})).toEqual([['teacher'], ['question']]);
	expect(kinds({ document: 'Rules' })).toEqual([['teacher', 'document'], ['question']]);
	expect(kinds(search)).toEqual([['teacher'], ['teacher', 'passages', 'question', 'teacher']]);
	expect(kinds({ ...search, document: 'Rules' })).toEqual([['teacher', 'document'], ['teacher', 'passages', 'question', 'teacher']]);
	expect(kinds({ rag: 'rubric_rag', promptTemplate: '{user_input}', document: 'Rules' })).toEqual([['teacher', 'document', 'rubric'], ['question']]);
	expect(kinds({ rag: 'rubric_rag', promptTemplate: 'Rubric: {context} Work: {user_input}' })).toEqual([['teacher'], ['teacher', 'rubric', 'teacher', 'question']]);
});

it('never reads the question as a template', () => {
	expect(promptExample({ ...settings, ...search }).user[2]).toEqual({ kind: 'question', text: 'All {context} fly.' });
	expect(promptExample({ ...settings, systemPrompt: ' ' }).system).toEqual([]);
});
