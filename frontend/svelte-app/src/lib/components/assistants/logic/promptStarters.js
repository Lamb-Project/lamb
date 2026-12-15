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
	if (!entry || entry.keyword !== source || !entry.templates) return '';
	const code = locale?.toLowerCase().replace('_', '-') || 'en';
	for (const language of [code, code.split('-')[0], 'en']) {
		const text = entry.templates[language];
		if (typeof text === 'string' && text.includes('{user_input}')) return text;
	}
	return '';
}
