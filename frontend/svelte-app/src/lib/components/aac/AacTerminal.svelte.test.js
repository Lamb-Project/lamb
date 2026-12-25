import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import { get } from 'svelte/store';
import { resetSidebar, sidebarBusy } from '$lib/stores/aacStore.svelte';
import Terminal from './AacTerminal.svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';

addMessages('en', en);
init({ fallbackLocale: 'en', initialLocale: 'en' });

const { send, session, stopImport } = vi.hoisted(() => ({ send: vi.fn(), session: vi.fn(), stopImport: vi.fn() }));
vi.mock('$lib/services/aacService', () => ({ getSession: session, sendMessageStream: send, sendMessage: vi.fn() }));
vi.mock('$lib/services/apiClient', async (actual) => ({ .../** @type {object} */ (await actual()), apiJson: stopImport }));
vi.mock('$lib/utils/renderMarkdown.js', () => ({ renderMarkdownWithMath: (/** @type {string} */ text) => text }));

afterEach(() => {
	cleanup();
	resetSidebar();
	send.mockReset();
	session.mockReset();
});

describe('LEGATUS terminal lifetime', () => {
	it('does not start a skill if its tab closes during the first render', async () => {
		const tab = render(Terminal, { sessionId: 'old', skillStartup: true });
		tab.unmount();
		await tick();
		expect(send).not.toHaveBeenCalled();
		expect(session).not.toHaveBeenCalled();
		expect(get(sidebarBusy)).toBe(false);
	});

	it('ignores events and metadata arriving after a closed stream', async () => {
		const pending = Promise.withResolvers();
		send.mockReturnValue(pending.promise);
		const tab = render(Terminal, { sessionId: 'old', skillStartup: true });
		await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
		const [id, input, chunk, done, error, status, signal] = send.mock.calls[0];
		expect([id, input]).toEqual(['old','[System: Skill startup]']);
		expect(signal.aborted).toBe(false);
		tab.unmount();
		expect(signal.aborted).toBe(true);
		const changed = vi.fn();
		window.addEventListener('lamb-tests-changed', changed);
		try {
			chunk('late');
			status({ status: 'tests_changed', assistant_id: 3 });
			error('late');
			done({});
			pending.resolve(undefined);
			await tick();
			expect(changed).not.toHaveBeenCalled();
			expect(session).not.toHaveBeenCalled();
			expect(get(sidebarBusy)).toBe(false);
		} finally {
			window.removeEventListener('lamb-tests-changed', changed);
		}
	});

	it('clears a failed stop once the import has ended', async () => {
		send.mockReturnValue(new Promise(() => {}));
		stopImport.mockRejectedValueOnce(new Error('offline'));
		render(Terminal, { sessionId: 'old', skillStartup: true });
		await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
		const status = send.mock.calls[0][5];
		status({ status: 'moodle_batch', batch_id: 'b1', current: 1, total: 2 });
		await tick();
		await fireEvent.click(screen.getAllByRole('button', { name: 'Stop' })[0]);
		await screen.findByText(en.legatusPanel.stopImportFailed);
		status({ status: 'moodle_batch', batch_id: 'b1', current: 2, total: 2 });
		await tick();
		expect(screen.queryByText(en.legatusPanel.stopImportFailed)).not.toBeNull();
		status({ status: 'tool_done', command: 'moodle import', success: true });
		await tick();
		expect(screen.queryByText(en.legatusPanel.stopImportFailed)).toBeNull();
	});

	it('keeps sending disabled after a failed resume until the same conversation loads', async () => {
		const retry = Promise.withResolvers();
		session.mockRejectedValueOnce(new Error('private upstream details')).mockReturnValueOnce(retry.promise);
		render(Terminal, { sessionId: 'lesson', resumed: true });
		const input = screen.getByLabelText('Message LAMB LEGATUS');
		expect((await screen.findByRole('alert')).textContent).toContain('Could not load the conversation.');
		expect(screen.queryByText(/upstream/)).toBeNull();
		expect(input.hasAttribute('disabled')).toBe(true);
		// The panel navigation must remain available, including New and History.
		expect(get(sidebarBusy)).toBe(false);
		await fireEvent.input(input, {target: {value: 'Keep my question'}});
		await fireEvent.keyDown(input, {key: 'Enter'});
		expect(send).not.toHaveBeenCalled();
		await fireEvent.click(screen.getByRole('button', {name:'Try again'}));
		expect(get(sidebarBusy)).toBe(true);
		expect(input.hasAttribute('disabled')).toBe(true);
		expect(session.mock.calls.map(call => call[0])).toEqual(['lesson', 'lesson']);
		retry.resolve({id:'lesson', conversation:[{role:'assistant',content:'Where we stopped'}]});
		await screen.findByText('Where we stopped');
		expect(screen.queryByRole('alert')).toBeNull();
		expect(input.hasAttribute('disabled')).toBe(false);
		expect(get(sidebarBusy)).toBe(false);
		expect(send).not.toHaveBeenCalled();
	});

	it('ignores a retry that finishes after the teacher switches conversations', async () => {
		const pending = Promise.withResolvers();
		session.mockRejectedValueOnce(new Error('offline')).mockReturnValueOnce(pending.promise);
		const first = render(Terminal, { sessionId: 'first', resumed: true });
		await fireEvent.click(await screen.findByRole('button', {name:'Try again'}));
		first.unmount();
		render(Terminal, { sessionId: 'next', firstMessage: 'Next class' });
		pending.resolve({id:'first',conversation:[{role:'assistant',content:'Previous class'}]});
		await tick();
		expect(screen.getByText('Next class')).toBeTruthy();
		expect(screen.queryByText('Previous class')).toBeNull();
		expect(get(sidebarBusy)).toBe(false);
		expect(send).not.toHaveBeenCalled();
	});

	it('unlocks on failure, accepts another message and refreshes once per turn', async () => {
		session.mockResolvedValue({});
		send.mockRejectedValueOnce(new Error('offline')).mockImplementationOnce(async (_id, _msg, chunk, done) => {
			chunk('recovered');
			done({});
		});
		render(Terminal, { sessionId: 'retry' });
		const input = screen.getByLabelText('Message LAMB LEGATUS');
		for (const text of ['original','retry']) {
			await fireEvent.input(input, {target: {value:text}});
			await fireEvent.keyDown(input, {key:'Enter'});
			await waitFor(() => expect(input.hasAttribute('disabled')).toBe(false));
		}
		expect(screen.getByText('Error: offline')).toBeTruthy();
		expect(screen.getByText('recovered')).toBeTruthy();
		expect(send.mock.calls.map(call => call[1])).toEqual(['original','retry']);
		expect(session).toHaveBeenCalledTimes(2);
		expect(get(sidebarBusy)).toBe(false);
	});
});
