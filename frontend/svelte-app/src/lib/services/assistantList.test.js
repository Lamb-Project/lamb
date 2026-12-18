import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getAssistants } from './assistantService';

vi.mock('$app/environment', () => ({ browser: true }));
vi.mock('$lib/config', () => ({ getApiUrl: (/** @type {string} */ path) => path }));
vi.mock('$lib/session/team', () => ({ activeToken: () => 'teacher' }));
vi.mock('$lib/services/apiClient', () => ({ apiAxios: {}, apiJson: vi.fn() }));

const request = vi.fn();
const lesson = { id: 8, name: 'Logic', metadata: '{"llm":"example"}' };
beforeEach(() => {
	vi.stubGlobal('fetch', request);
});
afterEach(() => {
	vi.unstubAllGlobals();
	request.mockReset();
});

it('accepts an empty account and an empty page beyond the last result', async () => {
	for (const total_count of [0, 3]) {
		const page = { assistants: [], total_count };
		request.mockResolvedValueOnce(Response.json(page));
		await expect(getAssistants(10, total_count ? 10 : 0)).resolves.toEqual(page);
	}
});

it('keeps normalized assistants and the server count on a valid page', async () => {
	request.mockResolvedValueOnce(Response.json({ assistants: [lesson], total_count: 21 }));
	expect(await getAssistants(10, 20)).toMatchObject({
		assistants: [{ id: 8, name: 'Logic', llm: 'example' }], total_count: 21
	});
});

it.each([
	{ assistants: null, total_count: 0 },
	{ assistants: [null], total_count: 1 },
	{ assistants: [{ name: 'Missing ID' }], total_count: 1 },
	{ assistants: [lesson] },
	{ assistants: [], total_count: -1 },
	{ assistants: [], total_count: 1 },
	{ assistants: [lesson], total_count: 0 }
])('rejects an incomplete list (%#)', async body => {
	request.mockResolvedValueOnce(Response.json(body));
	await expect(getAssistants()).rejects.toThrow('Invalid assistant list');
});
