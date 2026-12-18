import { afterEach, expect, it, vi } from 'vitest';
import { createAssistant, updateAssistant, UnconfirmedAssistantSave } from './assistantService.js';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('$app/environment', () => ({ browser: true }));
vi.mock('$lib/session/team', () => ({ activeToken: () => 'fixture' }));
vi.mock('$lib/config', () => ({ getApiUrl: (path: string) => path }));
vi.mock('$lib/services/apiClient', () => ({ apiAxios: { post }, apiJson: vi.fn() }));

afterEach(() => {
	vi.useRealTimers();
	vi.unstubAllGlobals();
	post.mockReset();
});

it('confirms the ID, bounds the wait and never automatically repeats a creation', async () => {
	post.mockResolvedValueOnce({ data: { assistant_id: 8 } });
	await expect(createAssistant({ name: 'Rocks' })).resolves.toMatchObject({ assistant_id: 8 });
	expect(post.mock.calls[0][2].timeout).toBe(30_000);
	post.mockRejectedValueOnce({ isAxiosError: true, code: 'ECONNABORTED' });
	await expect(createAssistant({ name: 'More rocks' })).rejects.toBeInstanceOf(UnconfirmedAssistantSave);
	expect(post).toHaveBeenCalledTimes(2);
});

it.each([null, {}, { assistant_id: false }, { assistant_id: '8' }, { assistant_id: -1 },
	{ assistant_id: 1.5 }, { assistant_id: Number.MAX_SAFE_INTEGER + 1 }])(
	'keeps the editor open for an invalid creation receipt %j', async data => {
		post.mockResolvedValueOnce({ data });
		await expect(createAssistant({ name: 'Rocks' })).rejects.toBeInstanceOf(UnconfirmedAssistantSave);
		expect(post).toHaveBeenCalledTimes(1);
	});

it('requires the updated ID and preserves an explicit rejection from the server', async () => {
	const send = vi.fn()
		.mockResolvedValueOnce(Response.json({ assistant_id: 8 }))
		.mockResolvedValueOnce(Response.json({ assistant_id: 9 }))
		.mockResolvedValueOnce(new Response('<html>Unavailable</html>'))
		.mockResolvedValueOnce(Response.json({ detail: 'Resolve conflict' }, { status: 409 }));
	vi.stubGlobal('fetch', send);
	await expect(updateAssistant(8, {
		description: undefined, enabled: false, system_prompt: undefined, owner: 'ignored'
	})).resolves.toMatchObject({ assistant_id: 8 });
	expect(JSON.parse(send.mock.calls[0][1].body)).toEqual({ description: '', enabled: false });
	await expect(updateAssistant(8, {})).rejects.toBeInstanceOf(UnconfirmedAssistantSave);
	await expect(updateAssistant(8, {})).rejects.toBeInstanceOf(UnconfirmedAssistantSave);
	await expect(updateAssistant(8, {})).rejects.toThrow('Resolve conflict');
	expect(send).toHaveBeenCalledTimes(4);
});

it('ends a stalled update once without issuing another write', async () => {
	vi.useFakeTimers();
	const send = vi.fn((_url: string, { signal }: { signal: AbortSignal }) =>
		new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(signal.reason))));
	vi.stubGlobal('fetch', send);
	const result = expect(updateAssistant(8, { description: 'First' })).rejects.toBeInstanceOf(UnconfirmedAssistantSave);
	await vi.advanceTimersByTimeAsync(30_000);
	await result;
	expect(send).toHaveBeenCalledTimes(1);
	expect(vi.getTimerCount()).toBe(0);
});
