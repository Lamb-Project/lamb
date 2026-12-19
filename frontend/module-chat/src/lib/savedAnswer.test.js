import { expect, it, vi } from 'vitest';
import { savedAnswer } from './savedAnswer.js';

const query = { id: 'myTurn', role: 'user' };
const response = { id: 'reply', role: 'assistant' };
const turn = { requestId: query.id, revision: 8, uncertain: true };
const old = { messages: [], revision: 8, answer_pending: false };
const waiting = { messages: [query], revision: 9, answer_pending: true };
const saved = { messages: [query, response], revision: 10, answer_pending: false };
const pause = async () => {};

it('can see both an old transcript and a pending question before a late answer', async () => {
	const read = vi.fn().mockResolvedValueOnce(old).mockResolvedValueOnce(waiting).mockResolvedValue(saved);
	expect(await savedAnswer(read, turn, pause)).toEqual({ saved, result: 'complete' });
	expect(read).toHaveBeenCalledTimes(3);
});

it('stops polling when a rejected turn has released its writer and restored the draft', async () => {
	const dismissed = { ...old, revision: 10 };
	const read = vi.fn().mockResolvedValueOnce(waiting).mockResolvedValue(dismissed);
	expect(await savedAnswer(read, turn, pause)).toEqual({ saved: dismissed, result: 'missing' });
	expect(read).toHaveBeenCalledTimes(2);
});

it('returns a saved stop without waiting for a later unrelated reply', async () => {
	const stopped = { ...saved, messages: [query, { ...response, interrupted: true }] };
	const read = vi.fn().mockResolvedValue(stopped);
	expect((await savedAnswer(read, turn, pause))?.result).toBe('interrupted');
	expect(read).toHaveBeenCalledOnce();
});

it('never promotes an unanswered question to a completed reply', async () => {
	const read = vi.fn().mockResolvedValue({ ...waiting, answer_pending: false });
	expect((await savedAnswer(read, turn, pause))?.result).toBe('unanswered');
	expect(read).toHaveBeenCalledOnce();
});

it('lets the learner retry a read after a prolonged delay, without resending the turn', async () => {
	const read = vi.fn().mockResolvedValue(waiting);
	expect(await savedAnswer(read, turn, pause)).toBeNull();
	expect(read).toHaveBeenCalledTimes(6);
	read.mockResolvedValue(saved);
	expect((await savedAnswer(read, turn, pause))?.result).toBe('complete');
});

it('keeps a failed read distinct from a missing turn', async () => {
	const read = vi.fn().mockRejectedValue(new Error('expired'));
	await expect(savedAnswer(read, turn, pause)).rejects.toThrow('expired');
	expect(read).toHaveBeenCalledOnce();
});
