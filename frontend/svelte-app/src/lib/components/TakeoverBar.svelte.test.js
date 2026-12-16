import { afterEach, expect, it, vi } from 'vitest';
import { render, cleanup, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import TakeoverBar from './TakeoverBar.svelte';

const { current, restore } = vi.hoisted(() => ({ current: vi.fn(), restore: vi.fn() }));
vi.mock('$lib/services/takeoverService', () => ({ currentTakeover: current }));
vi.mock('$lib/session/takeover', () => ({ returnFromTakeover: restore }));
vi.mock('$lib/stores/userStore', async () => {
	const { writable } = await import('svelte/store');
	return { user: writable({ token:'acting' }) };
});

afterEach(() => {
	cleanup();
	localStorage.removeItem('userToken');
	current.mockReset();
	restore.mockReset();
});

it('restores the administrator when the current takeover has ended', async () => {
	localStorage.setItem('userToken', 'acting');
	current.mockResolvedValue({active:false});
	render(TakeoverBar);
	await waitFor(() => expect(restore).toHaveBeenCalledWith(false));
});

for (const reason of ['unmounted', 'signed in elsewhere']) {
	for (const outcome of ['ended', 'failed']) {
		it('ignores a late response when ' + reason + ' (' + outcome + ')', async () => {
			localStorage.setItem('userToken', 'acting');
			const pending = Promise.withResolvers();
			current.mockReturnValue(pending.promise);
			const bar = render(TakeoverBar);
			expect(current).toHaveBeenCalledWith('acting');
			if (reason === 'unmounted') bar.unmount();
			else localStorage.setItem('userToken', 'new creator');
			if (outcome === 'ended') pending.resolve({active:false});
			else pending.reject(new Error('interrupted'));
			await tick();
			expect(restore).not.toHaveBeenCalled();
		});
	}
}
