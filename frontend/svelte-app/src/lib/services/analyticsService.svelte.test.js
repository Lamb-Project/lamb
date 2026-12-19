import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { exportAssistantChats, getAssistantChats, getChatDetail, getAssistantStats, getAssistantTimeline } from './analyticsService';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('$app/environment', () => ({ browser: true }));
vi.mock('$lib/config', () => ({ getApiUrl: (/** @type {string} */ url) => url }));
vi.mock('$lib/services/apiClient', () => ({ apiAxios: { get } }));

describe('assistant CSV export', () => {
    beforeEach(() => {
        vi.useFakeTimers();
        localStorage.setItem('userToken', 'example-token');
        vi.stubGlobal('URL', { createObjectURL: vi.fn(() => 'blob:example'), revokeObjectURL: vi.fn() });
    });
    afterEach(() => {
        localStorage.removeItem('userToken');
        vi.useRealTimers();
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
        get.mockReset();
    });

    it('authenticates, preserves filters and downloads the named file once', async () => {
        const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
        const data = new Blob(['one,two']);
        get.mockResolvedValue({
            data,
            headers: {
                'content-type': 'text/csv; charset=utf-8',
                'content-disposition': "attachment; filename*=UTF-8''Curs%20d%27avui.csv"
            }
        });
        await exportAssistantChats(7, { source: 'lamb_internal', userId: 'u2', searchContent: 'a&b', startDate: '2026-03-01' });
        expect(get).toHaveBeenCalledWith(
            '/analytics/assistant/7/chats/export?start_date=2026-03-01&source=lamb_internal&user_id=u2&search_content=a%26b',
            expect.objectContaining({ responseType: 'blob', headers: expect.objectContaining({ Authorization: 'Bearer example-token' }) })
        );
        expect(click).toHaveBeenCalledOnce();
        expect(click.mock.contexts[0]).toMatchObject({ download: "Curs d'avui.csv", isConnected: false });
        expect(URL.createObjectURL).toHaveBeenCalledWith(data);
        vi.runAllTimers();
        expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:example');
    });

    it('sends the selected origin to every activity view and encodes the id once', async () => {
        get.mockResolvedValue({ data: {} });
        const filters = { startDate: '2026-02-01', endDate: '2026-02-12', source: 'api' };
        await getAssistantChats(7, filters);
        await getAssistantStats(7, filters);
        await getAssistantTimeline(7, filters);
        await getChatDetail(7, 'a?b', 'api');
        for (const [url] of get.mock.calls.slice(0, 3)) {
            const query = new URLSearchParams(url.split('?')[1]);
            expect(query.get('source')).toBe('api');
            expect(query.get('start_date')).toBe(filters.startDate);
            expect(query.get('end_date')).toBe(filters.endDate);
        }
        expect(get.mock.calls[3][0]).toBe('/analytics/assistant/7/chats/a%3Fb?source=api');
    });

    it.each(['text/html', 'text/csvx', undefined])('rejects invalid CSV responses (%s)', async type => {
        get.mockResolvedValue({ headers: { 'content-type': type } });
        await expect(exportAssistantChats(7)).rejects.toThrow('Expected CSV');
        expect(URL.createObjectURL).not.toHaveBeenCalled();
    });

    it('makes no request after logout', async () => {
        localStorage.removeItem('userToken');
        await expect(exportAssistantChats(7)).rejects.toThrow('Not authenticated');
        expect(get).not.toHaveBeenCalled();
    });
});
