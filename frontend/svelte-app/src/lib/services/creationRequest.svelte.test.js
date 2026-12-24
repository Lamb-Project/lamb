import { afterEach, describe, it, expect, vi, beforeEach } from 'vitest';
import { webcrypto } from 'node:crypto';
import { postCreation } from './creationRequest';

const apiFetch = vi.hoisted(() => vi.fn());
const token = vi.hoisted(() => vi.fn());
vi.mock('$lib/session/team', () => ({ activeToken: token }));
afterEach(() => vi.unstubAllGlobals());
vi.mock('$lib/services/apiClient', () => ({ apiFetch }));

const saved = { ok: true, json: async () => ({ id: 'resource' }) };
/** @param {number} n */
const number = n => apiFetch.mock.calls[n][1].headers['Idempotency-Key'];

describe('numbered saves', () => {
    beforeEach(() => {
        vi.stubGlobal('crypto', webcrypto);
        apiFetch.mockReset();
        sessionStorage.clear();
    });

    it('reuses one number for a lost reply and starts fresh after success', async () => {
        apiFetch.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(saved);
        const form = new FormData();
        form.append('title', 'test');
        await postCreation('/rubrics', { body: form });
        await postCreation('/rubrics', { body: form });
        expect(number(0)).toEqual(number(1));
        expect(number(1)).not.toEqual(number(2));
        expect(sessionStorage.length).toBe(0);
    });

    it('retains the number through manual retry without retaining the body', async () => {
        apiFetch.mockResolvedValueOnce({ ok: false, status: 502 })
            .mockResolvedValueOnce({ ok: true, json: async () => ({}) }).mockResolvedValue(saved);
        const save = () => postCreation('/rubrics', { body: 'private' }, value => Boolean(value.id));
        await expect(save()).rejects.toThrow('Try again');
        expect(apiFetch).toHaveBeenCalledTimes(2);
        expect(JSON.stringify(sessionStorage)).not.toContain('private');
        await save();
        expect(number(2)).toEqual(number(0));
    });

    it('does not send a retry in a different workspace', async () => {
        token.mockReturnValueOnce('original').mockReturnValueOnce('another');
        apiFetch.mockRejectedValue(new Error('offline'));
        await expect(postCreation('/rubrics', { headers: { Authorization: 'Bearer original' } }))
            .rejects.toThrow('Workspace changed');
        expect(apiFetch).toHaveBeenCalledTimes(1);
    });

    it('never retries a refusal', async () => {
        apiFetch.mockResolvedValue({ ok: false, status: 410, json: async () => ({detail: 'Deleted'}) });
        await expect(postCreation('/rubrics', {})).rejects.toThrow('Deleted');
        expect(apiFetch).toHaveBeenCalledTimes(1);
    });
});
