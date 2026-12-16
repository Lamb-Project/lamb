import { expect, it } from 'vitest';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';
import { setupField, setupKind } from './setupLabels.js';

for (const [language, catalog] of Object.entries({ en, es, ca, eu })) {
    it(`labels setup without rewriting server values in ${language}`, () => {
        const labels = new Map(Object.entries(catalog.setupHub.steps));
        expect([...labels.keys()].sort()).toEqual(Object.keys(en.setupHub.steps).sort());
        /** @param {string} key */
        const translate = key => {
            const text = labels.get(key);
            expect(text, key).toBeTruthy();
            return text ?? '';
        };
        const options = ['none','system_prompt','submission','custom'].map(value => ({ value, label:value }));
        const field = { name:'assignment_to_evaluator', type:'radio', label:'Instructions', options };
        const localized = setupField('file_evaluation', field, translate);
        expect(localized.label).toBe(translate('file_evaluation_assignment_to_evaluator'));
        expect(localized.options[0]).toEqual({
            value:'none', label:translate('file_evaluation_assignment_to_evaluator_none')
        });
        expect(localized.options[3]).toBe(options[3]);
        expect(options[0].label).toBe('none');
        expect(setupField('llm_access', { name:'title' }, translate).label)
            .not.toBe(setupField('file_evaluation', { name:'title' }, translate).label);
        const choice = { name:'language', options:[{ value:'ca', label:'Català' }] };
        expect(setupField('file_evaluation', choice, translate).options).toBe(choice.options);
        const plugin = { name:'survey', display_name:'Teacher survey' };
        expect(setupField(plugin.name, field, translate)).toBe(field);
        expect(setupKind(plugin, translate)).toBe(plugin);
        expect(setupKind({ name:'chat' }, translate).display_name).toBe(translate('chat_name'));
    });
}
