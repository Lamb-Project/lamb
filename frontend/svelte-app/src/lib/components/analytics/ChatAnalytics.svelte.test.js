import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, waitFor, fireEvent } from '@testing-library/svelte';
import { init, register, waitLocale } from 'svelte-i18n';
import ChatAnalytics from './ChatAnalytics.svelte';
import { getAssistantChats, getChatDetail, getAssistantStats, exportAssistantChats } from '$lib/services/analyticsService';

register('en', () => import('$lib/locales/en.json'));
init({ fallbackLocale: 'en', initialLocale: 'en' });
vi.mock('$lib/i18n', async () => import('svelte-i18n'));
vi.mock('$lib/services/analyticsService', () => ({
    getAssistantStats: vi.fn(), getAssistantChats: vi.fn(), getChatDetail: vi.fn(),
    getAssistantTimeline: vi.fn(async () => ({ data: [] })), exportAssistantChats: vi.fn(),
    formatShortDate: () => '1 Dec', formatDate: () => '1 Dec'
}));

const assistant = { id: 8, name: 'Course tutor' };
const row = { id: 'same', message_count: 2, created_at: '2026-12-01', updated_at: '2026-12-02' };
const app = { ...row, source: 'api', title: 'External question' };
const classroom = { ...row, source: 'activity', title: 'Class question' };

beforeEach(async () => {
    await waitLocale('en');
    vi.mocked(getAssistantStats).mockResolvedValue({ assistant_id: 8, period: {}, stats: {
        api_calls: 3, api_calls_without_history: 1, total_messages: 4, total_chats: 2,
        unique_users: 1, avg_messages_per_chat: 2
    } });
    vi.mocked(getAssistantChats).mockResolvedValue({
        chats: [classroom, app], total: 2, page: 1, total_pages: 1, per_page: 20
    });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('keeps conversations with matching ids separate and exports only the selected origin', async () => {
    const view = render(ChatAnalytics, { assistant });
    expect(await view.findByText('Class question')).toBeTruthy();
    expect(view.getByText(/External apps made 3 calls/)).toBeTruthy();
    const waiting = Promise.withResolvers();
    vi.mocked(getChatDetail).mockReturnValueOnce(waiting.promise);
    await fireEvent.click(view.getByText('Class question'));
    expect(getChatDetail).toHaveBeenCalledWith(8, 'same', 'activity');
    expect(view.getAllByText('External question')).toHaveLength(1);
    vi.mocked(getAssistantChats).mockResolvedValueOnce({
        chats: [app], total: 1, page: 1, total_pages: 1, per_page: 20
    });
    await fireEvent.change(view.getByRole('combobox', { name: /Origin/ }), { target: { value: 'api' } });
    await waitFor(() => expect(getAssistantChats).toHaveBeenLastCalledWith(8, expect.objectContaining({ source: 'api' })));
    waiting.resolve({ messages: [{ content: 'Late course response', role: 'user' }] });
    expect(await view.findByText('External question')).toBeTruthy();
    expect(view.queryByText('Class question')).toBeNull();
    expect(view.queryByText('Late course response')).toBeNull();
    await fireEvent.click(view.getByRole('button', { name: /CSV/ }));
    expect(exportAssistantChats).toHaveBeenCalledWith(8, expect.objectContaining({ source: 'api' }));
});

it('loads counts without requesting transcripts or offering export in aggregate mode', async () => {
    const view = render(ChatAnalytics, { assistant, aggregateOnly: true });
    expect(await view.findByText(/External apps made 3 calls/)).toBeTruthy();
    expect(getAssistantChats).not.toHaveBeenCalled();
    expect(view.queryByRole('button', { name: /CSV/ })).toBeNull();
});
