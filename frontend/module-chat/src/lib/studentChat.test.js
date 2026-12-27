import { describe, expect, it, vi } from 'vitest';
import { savedTurn, turnId, activityClient, messageTooLong } from './studentChat.js';

describe('the chat request', () => {
	it('counts the same characters as Turn.content without splitting emoji', () => {
		for (const character of ['x', 'ç', '📐']) {
			const draft = character.repeat(16000);
			expect(messageTooLong(draft)).toBe(false);
			expect(messageTooLong(draft + 'x')).toBe(true);
		}
		expect(messageTooLong('a'.repeat(15999) + '📐')).toBe(false);
		expect(messageTooLong('📐' + 'a'.repeat(16000))).toBe(true);
	});
	it('supports a LAN browser with getRandomValues only', () => {
		const id = turnId({getRandomValues: data => data});
		expect(id).toBe('00000000-0000-4000-8000-000000000000');
		expect(() => turnId(/** @type {Crypto} */ ({}))).toThrow('unavailable');
	});
	it('distinguishes a saved question, its answer and an unrelated follow-up', () => {
		const q = {id:'q',role:'user'};
		const more = {id:'q2',role:'user'};
		const answer = {id:'a',role:'assistant'};
		expect(savedTurn([], 'q')).toBe('missing');
		expect(savedTurn([q], 'q')).toBe('unanswered');
		expect(savedTurn([q,more,answer], 'q')).toBe('unanswered');
		expect(savedTurn([q,answer], 'q')).toBe('complete');
		expect(savedTurn([q,{...answer,interrupted:true}], 'q')).toBe('interrupted');
	});
});
	it('explains why a retired assistant cannot answer', async () => {
		const response = new Response(JSON.stringify({detail:'Image generation is not available'}), {status:503});
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
		try {
			await expect(activityClient('12').turn('chat', {}, new AbortController().signal, vi.fn()))
				.rejects.toThrow('imageUnavailable');
		} finally { vi.unstubAllGlobals(); }
	});
	it.each(['imageRejected', 'requestTooLong', 'unrecognized'])('filters the stream error %s', async code => {
		const response = new Response(JSON.stringify({error:code}) + '\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
		try {
			const text = vi.fn();
			await expect(activityClient('12').turn('chat', {}, new AbortController().signal, text))
				.rejects.toThrow(code === 'unrecognized' ? 'interrupted' : code);
			expect(text).not.toHaveBeenCalled();
		} finally { vi.unstubAllGlobals(); }
	});
