import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { aiModifyRubric } from './rubricService';
import { apiFetch } from '$lib/services/apiClient';

vi.mock('$app/environment', () => ({ browser: true }));
vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn() }));

const send = vi.mocked(apiFetch);
const valid = { success: true, rubric: { rubricId: 'draft', criteria: [{ id: 'c1' }] } };

describe('rubric revision preview', () => {
    beforeEach(() => {
        vi.stubGlobal('localStorage', { getItem: (key: string) => key === 'userToken' ? 'test' : null });
        vi.stubGlobal('sessionStorage', { getItem: () => null });
    });
    afterEach(() => {
        vi.unstubAllGlobals();
        vi.resetAllMocks();
    });

    it('sends one multipart instruction and never saves the draft', async () => {
        send.mockResolvedValue(Response.json(valid));
        const result = await aiModifyRubric('draft', '  Millora la rúbrica.  ');
        expect(result).toMatchObject(valid);
        expect(result.rubric_data).toBe(result.rubric);
        expect(send).toHaveBeenCalledOnce();
        const [route, options] = send.mock.calls[0];
        expect(route).toBe('/rubrics/draft/ai-modify');
        expect(options).toMatchObject({ method: 'POST', body: expect.any(FormData) });
        expect((options?.body as FormData).get('prompt')).toBe('Millora la rúbrica.');
        expect(options).not.toHaveProperty('headers');
    });

    it.each([
        { success: false }, {}, { ...valid, rubric: { ...valid.rubric, rubricId: 'other' } },
        { ...valid, rubric: { ...valid.rubric, criteria: [] } }
    ])('discards an invalid preview %#', async (reply) => {
        send.mockResolvedValue(Response.json(reply));
        await expect(aiModifyRubric('draft', 'Explain evidence')).rejects.toThrow('preview');
    });

    it('reports an unavailable provider without retrying a chargeable request', async () => {
        send.mockResolvedValue(Response.json({ detail: 'Unavailable' }, { status: 503 }));
        await expect(aiModifyRubric('draft', 'Explain evidence')).rejects.toThrow('Unavailable');
        expect(send).toHaveBeenCalledOnce();
    });
});
