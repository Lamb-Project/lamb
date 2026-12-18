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

const { send, session } = vi.hoisted(() => ({ send: vi.fn(), session: vi.fn() }));
vi.mock('$lib/services/aacService', () => ({ getSession: session, sendMessageStream: send, sendMessage: vi.fn() }));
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
