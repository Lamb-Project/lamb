import { describe, expect, it } from 'vitest';
import { sanitizeName } from './nameSanitizer.js';

describe('sanitizeName', () => {
	it.each([
		['Excursión', 'excursion'],
		['Química orgànica', 'quimica_organica'],
		["Col·legi d'Enginyeria", 'collegi_denginyeria'],
		['Año español', 'ano_espanol'],
		['Excursio\u0301n', 'excursion'],
		['数学', 'untitled']
	])('previews %s the way the server saves it', (name, expected) => {
		expect(sanitizeName(name)).toEqual({ sanitized: expected, wasModified: true });
	});

	it('leaves a plain name alone', () => {
		expect(sanitizeName('test_123')).toEqual({ sanitized: 'test_123', wasModified: false });
	});
});
