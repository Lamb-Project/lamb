import { render, screen, fireEvent, cleanup } from '@testing-library/svelte';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { addMessages, init, locale, waitLocale } from 'svelte-i18n';
import { tick } from 'svelte';
import en from '$lib/locales/en.json';
import es from '$lib/locales/es.json';
import ca from '$lib/locales/ca.json';
import eu from '$lib/locales/eu.json';
import PromptSnippets from './PromptSnippets.svelte';

const catalogs = { en, es, ca, eu };
const examples = ['language', 'paraphrase', 'evidence', 'citations', 'hint', 'feedback'] as const;

beforeAll(async () => {
    for (const [language, messages] of Object.entries(catalogs)) addMessages(language, messages);
    await init({ initialLocale: 'en', fallbackLocale: 'en' });
});
afterEach(cleanup);

describe('optional instructions', () => {
    for (const [language, { promptSnippets: labels }] of Object.entries(catalogs)) {
        it(`previews every ${language} instruction before appending it once`, async () => {
            await locale.set(language);
            await waitLocale();
            const onchange = vi.fn();
            const { container } = render(PromptSnippets, { value: 'Keep my lesson', onchange });
            await fireEvent.click(container.querySelector('summary')!);
            const selector = screen.getByRole('combobox', { name: labels.choose });
            for (const [index, example] of examples.entries()) {
                await fireEvent.change(selector, { target: { value: example } });
                expect(onchange).toHaveBeenCalledTimes(index);
                expect(screen.getByTestId('snippet-preview').textContent).toBe(labels[`${example}Text`]);
                const add = screen.getByRole('button', { name: labels.add });
                expect(add.getAttribute('type')).toBe('button');
                await fireEvent.click(add);
                expect(onchange).toHaveBeenCalledTimes(index + 1);
                expect(screen.getByRole('button', { name: labels.added }).hasAttribute('disabled')).toBe(true);
            }
            await fireEvent.change(selector, { target: { value: 'language' } });
            expect(screen.getByRole('button', { name: labels.added }).hasAttribute('disabled')).toBe(true);
        });
    }

    it('updates the preview on language change without writing to the draft', async () => {
        await locale.set('en');
        const onchange = vi.fn();
        const { container } = render(PromptSnippets, { value: en.promptSnippets.languageText, onchange });
        await fireEvent.click(container.querySelector('summary')!);
        expect(screen.getByRole('button').hasAttribute('disabled')).toBe(true);
        await locale.set('ca');
        await waitLocale();
        await tick();
        expect(screen.getByTestId('snippet-preview').textContent).toBe(ca.promptSnippets.languageText);
        expect(screen.getByRole('button').hasAttribute('disabled')).toBe(false);
        expect(onchange).not.toHaveBeenCalled();
    });
});
