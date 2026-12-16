import { beforeEach, expect, it, vi } from 'vitest';
import { apiFetch } from './apiClient.js';
import { permission, readEditor, saveShares, splitRecipients } from './assistantSharing.js';

vi.mock('./apiClient.js', () => ({ apiFetch: vi.fn() }));

const mocked = vi.mocked(apiFetch);
const existing = { shared_by_name: 'Instructor', user_id: 23, user_email: 'teacher@example.invalid', user_name: 'Teacher' };
const directory = [{ email: 'colleague@example.invalid', name: 'Colleague' }];
const args = /** @type {const} */ ([4, 'test', new AbortController().signal]);
/** @param {unknown} value */
const response = (value, status = 200) => Response.json(value, {status});

beforeEach(() => vi.resetAllMocks());

it('retains the administrator’s own grant, even when absent from the directory', () => {
	const rows = splitRecipients([existing], [...directory, ...directory]);
	expect(rows.shared).toEqual([{ name: 'Teacher', email: existing.user_email }]);
	expect(rows.expected).toEqual([23]);
	expect(rows.available).toEqual(directory);
});

it.each([null, {}, false, [{ user_id: 1 }], [existing, existing]])('rejects invalid grant data %j', async value => {
	mocked.mockResolvedValueOnce(response(value)).mockResolvedValueOnce(response(directory));
	await expect(readEditor(...args)).rejects.toThrow('incomplete');
});

it.each([0, 1])('requires both reads before editing, failure %i', async index => {
	const results = [response([existing]), response(directory)];
	results[index] = response({}, 503);
	mocked.mockResolvedValueOnce(results[0]).mockResolvedValueOnce(results[1]);
	await expect(readEditor(...args)).rejects.toThrow('unavailable');
});

it('does not interpret missing permission as permission to edit', async () => {
	mocked.mockResolvedValueOnce(response({}));
	await expect(permission('test', args[2])).rejects.toThrow('incomplete');
});

it('includes the original membership even for an explicit empty replacement', async () => {
	mocked.mockResolvedValueOnce(response([]));
	await expect(saveShares(...args, [], [23])).resolves.toEqual([]);
	const [path, options] = mocked.mock.calls[0];
	expect(path).toBe('/lamb/assistant-sharing/shares/4');
	expect(options?.signal).toBe(args[2]);
	expect(JSON.parse(String(options?.body))).toEqual({ user_emails: [], expected_user_ids: [23] });
});

it.each([409, 200])('reports stale edits and unexpected partial readback without retrying (%i)', async status => {
	mocked.mockResolvedValueOnce(response([existing], status));
	await expect(saveShares(...args, [], [23])).rejects.toThrow('conflict');
	expect(apiFetch).toHaveBeenCalledTimes(1);
});
