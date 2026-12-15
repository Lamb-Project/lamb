import { afterEach, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/svelte';
import { addMessages, init, locale, waitLocale } from 'svelte-i18n';
import { getCleanupStatus } from '$lib/services/libraryService';
import LibraryCleanup from './LibraryCleanup.svelte';
import en from '$lib/locales/en.json';
import es from '$lib/locales/es.json';
import ca from '$lib/locales/ca.json';
import eu from '$lib/locales/eu.json';

vi.mock('$lib/services/libraryService', () => ({ getCleanupStatus: vi.fn() }));
const languages = { en, es, ca, eu };
for (const [lang, text] of Object.entries(languages)) addMessages(lang, text);
init({ initialLocale: 'en', fallbackLocale: 'en' });
const status = vi.mocked(getCleanupStatus);
const name = 'Materials <3';
const dismiss = vi.fn();
const show = () => render(LibraryCleanup, { name, receipt: 28, dismiss });
const message = () => screen.getByRole('status').textContent?.trim();
afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.resetAllMocks();
    locale.set('en');
});

for (const [lang, text] of Object.entries(languages)) {
    it('shows pending, retrying and confirmed removal in ' + lang, async () => {
        locale.set(lang);
        await waitLocale(lang);
        vi.useFakeTimers();
        status.mockResolvedValueOnce('retrying').mockResolvedValueOnce('complete');
        show();
        const labels = text.libraryCleanup;
        expect(message()).toBe(labels.pending.replace('{name}',name));
        await vi.advanceTimersByTimeAsync(600);
        expect(message()).toBe(labels.retrying.replace('{name}',name));
        expect(status.mock.calls[0][0]).toBe(28);
        await vi.advanceTimersByTimeAsync(1200);
        expect(message()).toBe(labels.complete.replace('{name}',name));
        await vi.advanceTimersByTimeAsync(300000);
        expect(status).toHaveBeenCalledTimes(2);
        await fireEvent.click(screen.getByRole('button', { name: labels.dismiss }));
        expect(dismiss).toHaveBeenCalledOnce();
    });
}

it('leaves completion unconfirmed without a receipt', async () => {
    vi.useFakeTimers();
    render(LibraryCleanup, {name, dismiss});
    await vi.advanceTimersByTimeAsync(10000);
    expect(message()).toBe(en.libraryCleanup.unknown.replace('{name}',name));
    expect(status).not.toHaveBeenCalled();
    expect(screen.queryByText(en.libraryCleanup.check)).toBeNull();
});

it('keeps transport failures private and checks again on request', async () => {
    vi.useFakeTimers();
    status.mockRejectedValueOnce(new Error('internal detail')).mockResolvedValueOnce('complete');
    show();
    await vi.advanceTimersByTimeAsync(600);
    expect(message()).toBe(en.libraryCleanup.unknown.replace('{name}',name));
    expect(document.body.textContent).not.toContain('internal detail');
    await fireEvent.click(screen.getByRole('button', {name: en.libraryCleanup.check}));
    await vi.advanceTimersByTimeAsync(0);
    expect(message()).toBe(en.libraryCleanup.complete.replace('{name}',name));
});

it('bounds polling when the worker is still busy', async () => {
    vi.useFakeTimers();
    status.mockResolvedValue('pending');
    show();
    await vi.advanceTimersByTimeAsync(300000);
    expect(status).toHaveBeenCalledTimes(6);
    expect(message()).toBe(en.libraryCleanup.pending.replace('{name}',name));
    expect(screen.getByText(en.libraryCleanup.check)).toBeInTheDocument();
});

it('aborts in-flight work and ignores late replies on navigation', async () => {
    vi.useFakeTimers();
    /** @type {() => void} */
    let finish = () => { throw new Error('No request'); };
    status.mockReturnValue(new Promise(resolve => {finish = () => resolve('pending');}));
    const view = show();
    await vi.advanceTimersByTimeAsync(600);
    const signal = status.mock.calls[0][1];
    view.unmount();
    expect(signal.aborted).toBe(true);
    finish();
    await vi.advanceTimersByTimeAsync(300000);
    expect(status).toHaveBeenCalledOnce();
});
