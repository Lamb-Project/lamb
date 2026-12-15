import { render, cleanup, screen, fireEvent } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import { tick } from 'svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import { goto } from '$app/navigation';
import { apiAxios } from '$lib/services/apiClient';
import Page from './+page.svelte';

addMessages('en', en);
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
    apiAxios: { get: vi.fn(() => new Promise(() => {})) },
}));

afterEach(() => {
    cleanup();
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
