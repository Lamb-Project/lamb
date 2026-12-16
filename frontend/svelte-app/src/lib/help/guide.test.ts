import { describe, it, expect } from 'vitest';
import { guideFor } from './guide';
import fallback from './help.md?raw';

describe('Creator help', () => {
    it.each([
        ['en-US','en','Start in the right organization'],
        ['CA_es','ca','Comença a l’organització del curs'],
        ['es','es','Empieza en la organización del curso'],
        ['eu','eu','Hasi ikastaroaren erakundean']
    ])('selects and packages the guide for %s', (locale, lang, heading) => {
        const guide = guideFor(locale);
        expect(guide.lang).toBe(lang);
        expect(guide.markdown).toContain('## ' + heading);
        expect(guide.markdown.match(/^## /gm)).toHaveLength(4);
        expect(guide.markdown).toContain('PDF');
    });
    it('uses the default for missing, invalid and unknown languages', () => {
        for (const locale of [undefined, null, '', 'fr', '../ca', 'eu/other']) {
            expect(guideFor(locale)).toEqual({ lang:'en', markdown:fallback });
        }
    });
    it('uses the default for a missing or blank translation', () => {
        expect(guideFor('ca', {}).markdown).toBe(fallback);
        expect(guideFor('es', { './help_es.md':'   ' }).markdown).toBe(fallback);
    });
});
