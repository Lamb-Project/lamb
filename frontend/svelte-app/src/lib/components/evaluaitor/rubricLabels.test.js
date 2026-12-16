import { describe, expect, it } from 'vitest';
import en from '../../locales/en.json';
import ca from '../../locales/ca.json';
import es from '../../locales/es.json';
import eu from '../../locales/eu.json';

describe('Rubrics labels', () => {
    it.each([
        ['English', en, 'Rubrics'],
        ['Catalan', ca, 'Rúbriques'],
        ['Spanish', es, 'Rúbricas'],
        ['Basque', eu, 'Errubrikak']
    ])('uses the same feature name in the %s menu and page', (_, messages, title) => {
        expect(messages.nav.rubrics).toBe(title);
        expect(messages.rubrics.title).toBe(title);
        expect(messages.rubrics.myRubrics).toBeTruthy();
        expect(messages.rubrics.createRubric).toBeTruthy();
        expect(JSON.stringify(messages.rubrics)).not.toMatch(/evalu[ae]itor|errubirka/i);
    });
});
