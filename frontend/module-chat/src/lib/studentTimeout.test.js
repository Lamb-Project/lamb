import { afterEach, expect, it, vi } from 'vitest';
import { activityClient } from './studentChat.js';

afterEach(() => {
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

const client = activityClient('3');

it.each(['read', 'upload', 'remove', 'turn'])('ends a stalled %s without repeating it', async kind => {
	vi.useFakeTimers();
	const fetch = vi.fn((_url, {signal}) => new Promise((_resolve, reject) => {
		signal.addEventListener('abort', () => reject(new Error('aborted')));
	}));
	vi.stubGlobal('fetch', fetch);
	const work = kind === 'read' ? client.json('/history')
		: kind === 'upload' ? client.upload('cid', new File(['ok'], 'read.txt'))
		: kind === 'remove' ? client.takeBack('cid', 'fid')
		: client.turn('cid', {}, new AbortController().signal, vi.fn());
	const checked = expect(work).rejects.toThrow('TimeoutError');
	await vi.advanceTimersByTimeAsync(300001);
	await checked;
	expect(fetch).toHaveBeenCalledOnce();
	expect(vi.getTimerCount()).toBe(0);
});

it('does not cap an answer that keeps making progress', async () => {
	vi.useFakeTimers();
	const encoder = new TextEncoder();
	/** @type {{output?:ReadableStreamDefaultController<Uint8Array>}} */
	const source = {};
	const stream = new ReadableStream({ start(c) { source.output = c; } });
	const output = source.output;
	if (!output) throw new Error('Stream did not open');
	let cancelled = false;
	vi.stubGlobal('fetch', /** @param {string} _url @param {{signal:AbortSignal}} options */
		async (_url, {signal}) => {
		signal.addEventListener('abort', () => { cancelled = true; });
		return new Response(stream);
	});
	const text = vi.fn();
	const answer = client.turn('cid', {}, new AbortController().signal, text);
	for (const delta of ['slow', ' and steady']) {
		await vi.advanceTimersByTimeAsync(180000);
		output.enqueue(encoder.encode(JSON.stringify({delta}) + '\n'));
	}
	output.enqueue(encoder.encode('{"done":true}\n'));
	output.close();
	await answer;
	expect(cancelled).toBe(false);
	expect(text.mock.calls).toEqual([['slow'], [' and steady']]);
	expect(vi.getTimerCount()).toBe(0);
});

it('forwards a learner stop before the timeout and releases the timer', async () => {
	vi.useFakeTimers();
	const control = new AbortController();
	vi.stubGlobal('fetch', /** @param {string} _url @param {{signal:AbortSignal}} options */
		(_url, {signal}) => new Promise((_resolve, reject) => {
		signal.addEventListener('abort', () => reject(new DOMException('Stopped', 'AbortError')));
	}));
	const answer = client.turn('cid', {}, control.signal, vi.fn());
	control.abort();
	await expect(answer).rejects.toMatchObject({name:'AbortError'});
	expect(vi.getTimerCount()).toBe(0);
});
