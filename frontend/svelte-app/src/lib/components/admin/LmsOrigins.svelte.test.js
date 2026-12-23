import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/svelte';
import '@testing-library/jest-dom/vitest';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import es from '$lib/locales/es.json';
import ca from '$lib/locales/ca.json';
import eu from '$lib/locales/eu.json';
vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));
import { apiJson } from '$lib/services/apiClient';
import LmsOrigins from './LmsOrigins.svelte';

const languages = { en, es, ca, eu };
for (const [code, messages] of Object.entries(languages)) addMessages(code, messages);
init({ fallbackLocale: 'en', initialLocale: 'en' });

const waiting = (guess, more = {}) => ({ id: 3, name: 'Arts', pending: true, origin: null, last: null,
    known: guess ? [guess] : [], guess, excluded: [], ...more });
const reply = (...organizations) => apiJson.mockResolvedValueOnce({ organizations });
const field = () => screen.findByRole('textbox');
const assign = () => screen.getByRole('button', { name: 'Assign LMS' });
const sent = () => JSON.parse(apiJson.mock.lastCall[1].body);

describe('LMS of each organization after an upgrade', () => {
    beforeEach(() => { cleanup(); vi.resetAllMocks(); locale.set('en'); });

    it('fills in the guess and waits for the administrator to confirm it', async () => {
        reply(waiting('north.example'));
        render(LmsOrigins);
        expect(await field()).toHaveValue('north.example');
        expect(screen.getByText(/filled in its best guess/)).toBeInTheDocument();
        expect(assign()).toBeDisabled();
        await fireEvent.click(screen.getByRole('checkbox'));
        reply();
        await fireEvent.click(assign());
        expect(await screen.findByText('All organizations have a confirmed LMS.')).toBeInTheDocument();
        expect(sent()).toEqual({ origin: 'north.example', confirmed: true });
    });

    it('sends the correction, asks again after an edit and keeps it on refresh', async () => {
        reply(waiting('north.example'));
        render(LmsOrigins);
        const input = await field();
        await fireEvent.click(screen.getByRole('checkbox'));
        await fireEvent.input(input, { target: { value: 'south.example' } });
        expect(assign()).toBeDisabled();
        reply(waiting('other.example'));
        await fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
        await vi.waitFor(() => expect(screen.getByRole('checkbox')).toBeEnabled());
        expect(await field()).toHaveValue('south.example');
        await fireEvent.click(screen.getByRole('checkbox'));
        reply();
        await fireEvent.click(assign());
        expect(sent()).toEqual({ origin: 'south.example', confirmed: true });
    });

    it('leaves the field empty without a guess and fills it when one appears', async () => {
        reply(waiting(null));
        render(LmsOrigins);
        expect(await field()).toHaveValue('');
        expect(screen.queryByText(/best guess/)).not.toBeInTheDocument();
        reply(waiting('late.example', { known: [], last: 'late.example' }));
        await fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
        await vi.waitFor(() => expect(screen.getByRole('textbox')).toHaveValue('late.example'));
        expect(assign()).toBeDisabled();
    });

    it.each(Object.entries(languages))('explains the guess in %s', async (code, messages) => {
        locale.set(code);
        reply(waiting('north.example'));
        render(LmsOrigins);
        expect(await screen.findByText(messages.ltiAccess.guess)).toBeInTheDocument();
    });
});
