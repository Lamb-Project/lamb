import { expect, it, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/svelte';
import { init, waitLocale, addMessages } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import History from './+page.svelte';

const sessions = vi.hoisted(() => vi.fn());
vi.mock('$lib/services/aacService', () => ({ getSessions: sessions, deleteSession: vi.fn() }));

it('offers a retry instead of presenting a failed history request as an empty list', async () => {
	addMessages('en', en);
	init({fallbackLocale:'en', initialLocale:'en'});
	await waitLocale('en');
	sessions.mockRejectedValueOnce(new Error('interrupted')).mockResolvedValueOnce([]);
	render(History);
	expect(await screen.findByText(en.aacSettings.historyLoadError)).toBeTruthy();
	expect(screen.queryByText('0 sessions')).toBeNull();
	await fireEvent.click(screen.getByText(en.aacSettings.retryHistory));
	expect(await screen.findByText('0 sessions')).toBeTruthy();
	expect(sessions).toHaveBeenCalledTimes(2);
	expect(screen.queryByRole('alert')).toBeNull();
});
