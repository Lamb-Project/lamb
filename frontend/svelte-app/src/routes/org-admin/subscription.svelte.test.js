import { render, cleanup, screen, fireEvent } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import { tick } from 'svelte';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';
import { goto } from '$app/navigation';
import { apiAxios } from '$lib/services/apiClient';
import Page from './+page.svelte';

for (const [code, messages] of Object.entries({ en, ca, es, eu })) addMessages(code, messages);
init({ fallbackLocale: 'en', initialLocale: 'en' });

const listeners = vi.hoisted(() => new Set());
const session = vi.hoisted(() => ({ isLoggedIn: false, token: '', email: 'test@example.invalid' }));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/stores', async () => {
    const { readable } = await import('svelte/store');
    return { page: readable({ url: new URL('http://localhost/org-admin') }) };
});
vi.mock('$lib/stores/userStore', () => ({
    user: {
        /** @param {(state: typeof session) => void} fn */
        subscribe(fn) {
            fn(session);
            const marker = Symbol();
            listeners.add(marker);
            return () => { listeners.delete(marker); };
        },
    },
}));
vi.mock('$lib/services/apiClient', () => ({
    apiAxios: { get: vi.fn(() => new Promise(() => {})), put: vi.fn(async () => ({})) },
}));

afterEach(async () => {
    cleanup();
    localStorage.removeItem('userToken');
    await locale.set('en');
    listeners.clear();
    vi.clearAllMocks();
});

it.each([true, false])('releases all user observers after leaving the page (signed in %s)', async (signedIn) => {
    Object.assign(session, { isLoggedIn: signedIn, token: signedIn ? 'fixture' : null });
    const before = listeners.size;
    for (let turn = 0; turn < 2; turn++) {
        const view = render(Page);
        await tick();
        expect(listeners.size).toBeGreaterThan(before);
        if (signedIn) {
            expect(apiAxios.get).toHaveBeenCalledWith(expect.stringContaining('/org-admin/dashboard'),
                expect.objectContaining({ headers: { Authorization: 'Bearer fixture' } }));
        } else {
            expect(apiAxios.get).not.toHaveBeenCalled();
            expect(goto).toHaveBeenCalledWith(expect.stringMatching(/\/auth$/), { replaceState: true });
        }
        view.unmount();
        await tick();
        expect(listeners.size).toBe(before);
    }
});

it('stays on a failed dashboard until the administrator retries', async () => {
    Object.assign(session, { isLoggedIn: true, token: 'fixture' });
    vi.mocked(apiAxios.get).mockRejectedValueOnce(new Error('Dashboard offline'));
    render(Page);
    await tick();
    await tick();
    expect(apiAxios.get).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Dashboard offline')).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: 'Dashboard' }));
    expect(apiAxios.get).toHaveBeenCalledTimes(2);
});

it.each([
    ['en', 'LTI Activities', '1 assistant', '2 assistants', 'Disable', 'Activity "Codi {x}" disabled.'],
    ['ca', 'Activitats LTI', '1 assistent', '2 assistents', 'Desactiva', 'S’ha desactivat l’activitat «Codi {x}».'],
    ['es', 'Actividades LTI', '1 asistente', '2 asistentes', 'Desactivar', 'Se ha desactivado la actividad «Codi {x}».'],
    ['eu', 'LTI jarduerak', '1 laguntzaile', '2 laguntzaile', 'Desgaitu', '«Codi {x}» jarduera desgaitu da.'],
])('translates activity counts and keeps status values intact in %s', async (code, tab, one, two, disable, feedback) => {
    await locale.set(code);
    Object.assign(session, { isLoggedIn: true, token: 'fixture' });
    localStorage.setItem('userToken', session.token);
    render(Page);
    await tick();
    vi.mocked(apiAxios.get).mockResolvedValueOnce({ data: { activities: [
        { id: 11, activity_name: 'Codi {x}', assistant_count: 1, status: 'active' },
        { id: 12, activity_name: 'Notes', assistant_count: 2, status: 'disabled' },
    ] } });
    await fireEvent.click(screen.getByRole('button', { name: tab }));
    expect(await screen.findByText(one)).toBeInTheDocument();
    expect(screen.getByText(two)).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: disable }));
    expect(apiAxios.put).toHaveBeenCalledWith(
        expect.stringMatching(/\/lti-activities\/11$/), { status: 'disabled' }, expect.any(Object)
    );
    expect(await screen.findByText(feedback)).toBeInTheDocument();
});

it('keeps the selected row when the language of the user controls changes', async () => {
    Object.assign(session, { isLoggedIn: true, token: 'fixture' });
    render(Page);
    await tick();
    vi.mocked(apiAxios.get).mockResolvedValueOnce({ data: [
        { id: 21, user_type: 'creator', name: 'Ona', email: 'ona@example.invalid', enabled: true },
    ] });
    await fireEvent.click(screen.getByRole('button', { name: 'Users' }));
    await fireEvent.click(await screen.findByRole('checkbox', { name: 'Select Ona' }));
    expect(screen.getByText('1 user selected')).toBeInTheDocument();
    const reads = vi.mocked(apiAxios.get).mock.calls.length;
    await locale.set('ca');
    await tick();
    expect(screen.getByRole('checkbox', { name: 'Selecciona Ona' })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Permet que Ona comparteixi' })).toBeInTheDocument();
    expect(screen.getByText('1 usuari seleccionat')).toBeInTheDocument();
    expect(apiAxios.get).toHaveBeenCalledTimes(reads);
    expect(apiAxios.put).not.toHaveBeenCalled();
});

it.each([
    [null, 'No s’han pogut carregar les activitats LTI.'],
    [{ isAxiosError: true, response: { data: { detail: 'Course unavailable' } } }, 'Course unavailable'],
    [{ isAxiosError: true, response: { data: { detail: [{}] } } }, 'No s’han pogut carregar les activitats LTI.'],
])('shows server detail or a readable localized error when fetching activities fails (%#)', async (reason, message) => {
    await locale.set('ca');
    Object.assign(session, { isLoggedIn: true, token: 'fixture' });
    localStorage.setItem('userToken', session.token);
    render(Page);
    await tick();
    vi.mocked(apiAxios.get).mockRejectedValueOnce(reason);
    await fireEvent.click(screen.getByRole('button', { name: 'Activitats LTI' }));
    expect(await screen.findByText(String(message))).toBeInTheDocument();
    expect(apiAxios.put).not.toHaveBeenCalled();
});
