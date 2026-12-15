import { afterEach, describe, expect, it, vi } from 'vitest';
import { activityClient } from './studentChat.js';

describe('student chat when a connection closes', () => {
	const chat = activityClient('9');
	afterEach(() => vi.unstubAllGlobals());

	it.each(['/history', '/chats/1234-abcd'])('reads %s again after a dropped connection', async path => {
		const fetch = vi.fn().mockRejectedValueOnce(new TypeError('connection reset'))
			.mockResolvedValueOnce(Response.json({ revision: 3 }));
		vi.stubGlobal('fetch', fetch);
		expect(await chat.json(path)).toEqual({ revision: 3 });
		expect(fetch).toHaveBeenCalledTimes(2);
		expect(fetch.mock.calls[0]).toEqual(fetch.mock.calls[1]);
		expect(fetch.mock.calls[0][1]).toMatchObject({ method: 'GET', cache: 'no-store', credentials: 'same-origin' });
	});

	it('can recover when the body stream breaks after the headers', async () => {
		const stream = new ReadableStream({ start(c) { c.error(new TypeError('incomplete body')); } });
		const fetch = vi.fn().mockResolvedValueOnce(new Response(stream))
			.mockResolvedValueOnce(Response.json({ chats: [] }));
		vi.stubGlobal('fetch', fetch);
		expect(await chat.json('/history', 'GET')).toEqual({ chats: [] });
		expect(fetch).toHaveBeenCalledTimes(2);
	});

	it('stops after the second failed read', async () => {
		const fetch = vi.fn().mockRejectedValueOnce(new TypeError('first')).mockRejectedValue(new TypeError('second'));
		vi.stubGlobal('fetch', fetch);
		await expect(chat.json('/history')).rejects.toThrow('second');
		expect(fetch).toHaveBeenCalledTimes(2);
	});

	it.each([401, 403, 404, 409, 429, 503])('surfaces HTTP %i immediately', async status => {
		const fetch = vi.fn().mockResolvedValue(Response.json({ detail: {} }, { status }));
		vi.stubGlobal('fetch', fetch);
		await expect(chat.json('/history')).rejects.toThrow();
		expect(fetch).toHaveBeenCalledTimes(1);
	});

	it('does not reissue a cancelled read or malformed response', async () => {
		const fetch = vi.fn().mockRejectedValueOnce(new DOMException('cancelled', 'AbortError'))
			.mockResolvedValueOnce(new Response('invalid'));
		vi.stubGlobal('fetch', fetch);
		await expect(chat.json('/history')).rejects.toMatchObject({ name: 'AbortError' });
		await expect(chat.json('/history')).rejects.toBeInstanceOf(SyntaxError);
		expect(fetch).toHaveBeenCalledTimes(2);
	});

	it('limits recovery to the two read endpoints', async () => {
		const fetch = vi.fn().mockRejectedValue(new TypeError('lost'));
		vi.stubGlobal('fetch', fetch);
		await expect(chat.json('/chats/id/files')).rejects.toThrow('lost');
		expect(fetch).toHaveBeenCalledTimes(1);
	});

	it('never repeats chat creation, a turn, an edit, file changes or exit', async () => {
		const fetch = vi.fn().mockRejectedValue(new TypeError('lost'));
		vi.stubGlobal('fetch', fetch);
		await expect(chat.json('/chats', 'POST', {})).rejects.toThrow('lost');
		await expect(chat.turn('id', {}, new AbortController().signal, vi.fn())).rejects.toThrow('lost');
		await expect(chat.json('/chats/id', 'PATCH', {})).rejects.toThrow('lost');
		await expect(chat.upload('id', new File(['a'], 'lesson.txt'))).rejects.toThrow('lost');
		await expect(chat.takeBack('id', 'file')).rejects.toThrow('lost');
		await expect(chat.json('/exit', 'POST', {})).rejects.toThrow('lost');
		expect(fetch.mock.calls.map(args => args[1].method)).toEqual(['POST','POST','PATCH','POST','DELETE','POST']);
	});
});
