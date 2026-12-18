import { isKbBasedRag, isSingleFileRag, isRubricRag } from '$lib/utils/ragProcessorHelpers.js';

// The original defaults.json value was copied into existing organization records.
// Match it exactly. Even an intentionally empty organization template is custom.
const bundledTemplate = "Eres un asistente de aprendizaje que ayuda a los estudiantes a aprender sobre un tema especifico. Utiliza el contexto para responder las preguntas del usuario.\nEste es el contexto:\n --- {context} --- \n\nAhora responde la pregunta del usuario: --- {user_input} --- \n";

/** @param {string | undefined} template */
export function followsPluginDefault(template) {
	return template === undefined || template === bundledTemplate;
}

/**
 * @typedef {Record<string, {keyword: string, templates: Record<string, string>}>} Starters
 * @param {Starters | undefined} starters
 * @param {string} processor
 * @param {string} source
 * @param {string | null | undefined} locale
 */
export function promptStarter(starters, processor, source, locale) {
	if (processor !== 'simple_augment') return '';
	const entry = starters?.[source];
	const templates = entry?.keyword === source ? entry.templates : undefined;
	const needsContext = isKbBasedRag(source) || isSingleFileRag(source);
	const code = locale?.toLowerCase().replace('_', '-') || 'en';
	for (const language of [code, code.split('-')[0], 'en']) {
		const text = templates?.[language];
		if (typeof text !== 'string' || !text.includes('{user_input}')) continue;
		if (needsContext && !text.includes('{context}')) continue;
		if (source === 'no_rag' && text.includes('{context}')) continue;
		return text;
	}
	// Older servers can omit starter metadata. Do not retain the last
	// source's instructions when the teacher changes the selected source.
	if (needsContext) return '{context}\n\n{user_input}';
	if (source === 'no_rag' || isRubricRag(source)) return '{user_input}';
	return '';
}
