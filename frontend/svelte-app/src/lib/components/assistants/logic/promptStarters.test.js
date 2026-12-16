import { describe, expect, it } from 'vitest';
import { followsPluginDefault, promptStarter } from './promptStarters';

const starters = {
	lesson: {
		keyword: 'lesson',
		templates: {
			'pt-br': 'Arquivo {user_input}',
			pt: 'Ficheiro {user_input}',
			en: 'File {user_input}'
		}
	}
};

describe('suggested prompt templates', () => {
	it('uses the specific locale, then its language, then English', () => {
		const pick = (/** @type {string|null} */ locale) => promptStarter(starters, 'simple_augment', 'lesson', locale);
		expect(pick('pt_BR')).toBe('Arquivo {user_input}');
		expect(pick('pt-PT')).toBe('Ficheiro {user_input}');
		expect(pick('ca')).toBe('File {user_input}');
		expect(pick(null)).toBe('File {user_input}');
	});

	it('leaves other processors, old servers and unexpected metadata alone', () => {
		expect(promptStarter(starters, 'custom', 'lesson', 'en')).toBe('');
		expect(promptStarter(starters, 'simple_augment', 'other', 'en')).toBe('');
		expect(promptStarter(undefined, 'simple_augment', 'lesson', 'en')).toBe('');
		expect(promptStarter({other: starters.lesson}, 'simple_augment', 'other', 'en')).toBe('');
		const malformed = JSON.parse('{"lesson":{"keyword":"lesson","templates":{"en":4}}}');
		expect(promptStarter(malformed, 'simple_augment', 'lesson', 'en')).toBe('');
	});

	it('preserves explicit blank and custom organization templates', () => {
		expect(followsPluginDefault(undefined)).toBe(true);
		for (const text of ['', '{user_input}', 'My course {context} {user_input}']) {
			expect(followsPluginDefault(text)).toBe(false);
		}
	});
});
