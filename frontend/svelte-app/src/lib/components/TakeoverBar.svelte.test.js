import { afterEach, expect, it, vi } from 'vitest';
import { render, cleanup, waitFor, fireEvent } from '@testing-library/svelte';
import { tick } from 'svelte';
import TakeoverBar from './TakeoverBar.svelte';

const { current, restore } = vi.hoisted(() => ({ current: vi.fn(), restore: vi.fn() }));
const { view, open } = vi.hoisted(() => ({ view: vi.fn(), open: vi.fn() }));
vi.mock('$lib/services/teams', () => ({ supportView: view }));
vi.mock('$lib/session/team', () => ({ openTeam: open }));
vi.mock('$lib/services/takeoverService', () => ({ currentTakeover: current }));
vi.mock('$lib/session/takeover', () => ({ returnFromTakeover: restore }));
vi.mock('$lib/stores/userStore', async () => {
	const { writable } = await import('svelte/store');
	return { user: writable({ token:'acting' }) };
});

afterEach(() => {
	cleanup();
	localStorage.removeItem('userToken');
	view.mockReset();
	open.mockReset();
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

const choices = [
	{ team_id: 8, name: 'Algebra', organization_name: 'School' },
	{ team_id: 7, name: 'Geometry', organization_name: 'College' }
];

async function acting(teams = choices) {
	localStorage.setItem('userToken', 'acting');
	current.mockResolvedValue({active: true, expires_at: 1893456000, user: {name: 'Ana'}, teams});
	const bar = render(TakeoverBar);
	await bar.findByRole('button', {name: 'Return to my account'});
	return bar;
}

it('keeps ordinary account support separate from Team access', async () => {
	const bar = await acting([]);
	expect(bar.queryByRole('combobox')).toBeNull();
	await fireEvent.click(bar.getByRole('button'));
	expect(restore).toHaveBeenCalledWith(true);
});

it('opens only the selected Team as a read-only support session', async () => {
	const bar = await acting();
	const selector = bar.getByRole('combobox');
	expect(selector.textContent).toContain('College › Geometry');
	await fireEvent.change(selector, {target: {value: '7'}});
	const session = {team: choices[1], support: true};
	view.mockResolvedValue(session);
	await fireEvent.click(bar.getByRole('button', {name: 'View Team'}));
	expect(view).toHaveBeenCalledWith(7, 'acting');
	expect(open).toHaveBeenCalledWith(session);
});

for (const reason of ['account changed', 'unmounted', 'returning']) {
	it('discards a late Team session when ' + reason, async () => {
		const bar = await acting();
		const pending = Promise.withResolvers();
		view.mockReturnValue(pending.promise);
		await fireEvent.click(bar.getByRole('button', {name: 'View Team'}));
		expect(view).toHaveBeenCalledWith(8, 'acting');
		if (reason === 'unmounted') bar.unmount();
		else if (reason === 'returning') await fireEvent.click(bar.getByRole('button', {name: 'Return to my account'}));
		else localStorage.setItem('userToken', 'another login');
		pending.resolve({team: choices[0], support: true});
		await tick();
		expect(open).not.toHaveBeenCalled();
	});
}

it('keeps the return action available on failure or a mismatched session', async () => {
	const bar = await acting();
	view.mockRejectedValueOnce(new Error('expired'))
		.mockResolvedValueOnce({team: choices[0]})
		.mockResolvedValueOnce({team: choices[1], support: true});
	for (let i = 0; i < 3; i++) {
		await fireEvent.click(bar.getByRole('button', {name: 'View Team'}));
		await bar.findByRole('alert');
		expect(open).not.toHaveBeenCalled();
	}
	await fireEvent.click(bar.getByRole('button', {name: 'Return to my account'}));
	expect(restore).toHaveBeenCalledWith(true);
});
