import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { exportAssistantChats } from './analyticsService';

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
        await exportAssistantChats(7, { userId: 'u2', searchContent: 'a&b', startDate: '2026-03-01' });
        expect(get).toHaveBeenCalledWith(
            '/analytics/assistant/7/chats/export?start_date=2026-03-01&user_id=u2&search_content=a%26b',
            expect.objectContaining({ responseType: 'blob', headers: expect.objectContaining({ Authorization: 'Bearer example-token' }) })
        );
        expect(click).toHaveBeenCalledOnce();
        expect(click.mock.contexts[0]).toMatchObject({ download: "Curs d'avui.csv", isConnected: false });
        expect(URL.createObjectURL).toHaveBeenCalledWith(data);
        vi.runAllTimers();
        expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:example');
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
