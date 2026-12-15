import { describe, expect, it } from 'vitest';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';

/** @param {string} text */
const placeholders = (text) => (text.match(/\{[a-zA-Z]+\}/g) ?? []).sort();

describe('rubric editor translations', () => {
    const base = new Map(Object.entries(en.rubrics.editor));
    for (const [language, catalog] of Object.entries({ en, es, ca, eu })) {
        it(`has the same fields and validation parameters in ${language}`, () => {
            const translations = new Map(Object.entries(catalog.rubrics.editor));
            expect([...translations.keys()].sort()).toEqual([...base.keys()].sort());
            for (const [field, text] of base) {
                const translated = translations.get(field) ?? '';
                expect(translated.trim(), field).not.toBe('');
                expect(placeholders(translated), field).toEqual(placeholders(text));
            }
            expect(placeholders(catalog.rubrics.editor.nameRequired)).toEqual(['{row}']);
        });
    }
});
