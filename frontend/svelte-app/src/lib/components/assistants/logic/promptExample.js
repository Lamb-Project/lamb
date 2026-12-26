/**
 * What the model would receive for a sample question, as labelled pieces. Nothing is sent or saved.
 * It follows backend/lamb/completions (main.py and pps/simple_augment.py).
 */
import { isKbBasedRag, isRubricRag } from '$lib/utils/ragProcessorHelpers.js';

/** @typedef {{ kind: 'teacher' | 'question' | 'passages' | 'document' | 'rubric', text: string }} Piece */

/**
 * @param {{ systemPrompt: string, promptTemplate: string, rag: string, document: string, question: string }} settings
 * `document` is the title of the fixed document, or empty.
 * @returns {{ system: Piece[], user: Piece[] }}
 */
export function promptExample({ systemPrompt, promptTemplate, rag, document, question }) {
	/** @type {Piece[]} */
	const system = [];
	if (systemPrompt.trim()) system.push({ kind: 'teacher', text: systemPrompt.trim() });
	if (document) system.push({ kind: 'document', text: document });
	// A rubric assistant saved the earlier way has its rubric at {context}.
	const earlier = isRubricRag(rag) && promptTemplate.includes('{context}');
	if (isRubricRag(rag) && !earlier) system.push({ kind: 'rubric', text: '' });

	const asked = /** @type {Piece} */ ({ kind: 'question', text: question });
	if (!promptTemplate.trim() || (isRubricRag(rag) && !earlier)) return { system, user: [asked] };
	/** @type {Piece[]} */
	const user = [];
	for (const part of promptTemplate.split(/(\{user_input\}|\{context\})/)) {
		if (part === '{user_input}') user.push(asked);
		else if (part !== '{context}') {
			if (part.trim()) user.push({ kind: 'teacher', text: part.trim() });
		} else if (earlier) user.push({ kind: 'rubric', text: '' });
		else if (isKbBasedRag(rag)) user.push({ kind: 'passages', text: '' });
	}
	return { system, user };
}
