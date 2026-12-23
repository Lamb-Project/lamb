import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/svelte';
import '@testing-library/jest-dom/vitest';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import es from '$lib/locales/es.json';
import ca from '$lib/locales/ca.json';
import eu from '$lib/locales/eu.json';
vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn() }));
import { apiFetch } from '$lib/services/apiClient';
import LtiAccessSettings from './LtiAccessSettings.svelte';

for (const [code, messages] of Object.entries({ en, es, ca, eu })) addMessages(code, messages);
init({ fallbackLocale: 'en', initialLocale: 'en' });

const reply = (data, status = 200) => ({ ok: status < 400, json: async () => data });
const open = { locked_instances: [], my_instance: '', seen_instances: [], can_type: false, whitelist_enabled: false, allowed_instances: [] };
const body = () => JSON.parse(apiFetch.mock.lastCall[1].body);

describe('optional LMS admission settings', () => {
    beforeEach(() => { cleanup(); vi.resetAllMocks(); locale.set('en'); });

    it('locks the organization to the LMS the administrator came from, with nothing to type', async () => {
        apiFetch.mockResolvedValueOnce(reply({ ...open, my_instance: 'atenea.upc.edu' }));
        render(LtiAccessSettings, { org: 'faculty' });
        expect(await screen.findByText(/No LMS origin/)).toBeInTheDocument();
        expect(apiFetch).toHaveBeenCalledWith('/admin/org-admin/settings/lti-access?org=faculty', { method: 'GET' });
        expect(screen.getByText('You opened LAMB from atenea.upc.edu.')).toBeInTheDocument();
        expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
        apiFetch.mockResolvedValueOnce(reply({ ...open, my_instance: 'atenea.upc.edu', locked_instances: ['atenea.upc.edu'] }));
        await fireEvent.click(screen.getByRole('button', { name: 'Assign LMS · atenea.upc.edu' }));
        await screen.findByText('LMS access settings saved.');
        expect(body()).toEqual({ locked_instances: ['atenea.upc.edu'] });
        expect(screen.getByText(/^Confirmed LMS/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Assign LMS · atenea.upc.edu' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Remove/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    });

    it('sends migrated organizations to the global administrator', async () => {
        apiFetch.mockResolvedValueOnce(reply({ ...open, pending: true, can_type: true, seen_instances: ['other.example'] }));
        render(LtiAccessSettings, {});
        expect(await screen.findByText(/global administrator must confirm/)).toBeInTheDocument();
        expect(screen.queryByRole('button')).not.toBeInTheDocument();
        expect(apiFetch).toHaveBeenCalledTimes(1);
    });

    it('lets the system administrator type an identifier and edit the whitelist before saving it', async () => {
        apiFetch.mockResolvedValueOnce(reply({ whitelist_enabled: false, allowed_instances: [], seen_instances: ['atenea.upc.edu'] }));
        render(LtiAccessSettings, { global: true });
        const checkbox = await screen.findByLabelText('Accept only the installations in this list');
        await fireEvent.click(checkbox);
        expect(screen.getByText(/every LTI 1.1 launch is refused/)).toBeInTheDocument();
        await fireEvent.click(screen.getByRole('button', { name: 'Add atenea.upc.edu' }));
        await fireEvent.input(screen.getByLabelText('Identifier, exactly as the LMS sends it'), { target: { value: ' campus virtual ' } });
        await fireEvent.click(screen.getByRole('button', { name: 'Add to the list' }));
        expect(apiFetch).toHaveBeenCalledTimes(1);  // nothing is sent until Save
        const saved = { whitelist_enabled: true, allowed_instances: ['atenea.upc.edu', 'campus virtual'] };
        apiFetch.mockResolvedValueOnce(reply({ ...saved, seen_instances: ['atenea.upc.edu'] }));
        await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
        await screen.findByText('LMS access settings saved.');
        expect(apiFetch.mock.lastCall[0]).toBe('/admin/lti-access');
        expect(body()).toEqual(saved);
    });

    it('is translated', async () => {
        locale.set('ca');
        apiFetch.mockResolvedValueOnce(reply({ ...open, my_instance: 'atenea.upc.edu' }));
        render(LtiAccessSettings, {});
        expect(await screen.findByRole('button', { name: 'Assigna l’LMS · atenea.upc.edu' })).toBeInTheDocument();
        expect(screen.getByRole('heading', { name: 'LMS de l’organització' })).toBeInTheDocument();
    });
});
