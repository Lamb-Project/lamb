import { render, screen, fireEvent, cleanup, within } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import { addMessages, init, locale, waitLocale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import es from '$lib/locales/es.json';
import ca from '$lib/locales/ca.json';
import eu from '$lib/locales/eu.json';
import History from './+page.svelte';
import Detail from './[id]/+page.svelte';

const api = vi.hoisted(() => ({ getSessions: vi.fn(), getSession: vi.fn(), deleteSession: vi.fn() }));
vi.mock('$lib/services/aacService', () => api);
vi.mock('$lib/stores/aacStore.svelte', () => ({ openTab: vi.fn() }));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/stores', async () => {
    const { readable } = await import('svelte/store');
    return { page: readable({ params: { id: 'class' } }) };
});
const catalogs = { en, es, ca, eu };
for (const [language, catalog] of Object.entries(catalogs)) addMessages(language, catalog);
init({ initialLocale: 'en', fallbackLocale: 'en' });
const item = {
    id: 'class', title: 'Test title', status: 'active', skill_id: 'create-assistant',
    created_at: '2021-01-02T03:04:05', updated_at: '2021-01-02T04:05:06',
    conversation: [{ role: 'user', content: 'Keep my words' }],
    tool_audit: [{ ts: '2021-01-02T04:05:00', command: 'list', success: false, elapsed_ms: 42 }]
};
afterEach(() => {
    cleanup();
    vi.resetAllMocks();
});

const cases = /** @type {const} */ ([
    ['en', '1 session', 'Today', 'Resume', 'Conversation'],
    ['es', '1 sesión', 'Hoy', 'Continuar', 'Conversación'],
    ['ca', '1 sessió', 'Avui', 'Continua', 'Conversa'],
    ['eu', 'Saio bat', 'Gaur', 'Jarraitu', 'Elkarrizketa']
]);
for (const [language, count, today, resume, conversation] of cases) {
    const messages = catalogs[language].agent.history;
    it('translates the list and active filters in ' + language, async () => {
        await locale.set(language);
        await waitLocale(language);
        api.getSessions.mockResolvedValueOnce([item]);
        render(History);
        expect(await screen.findByText(count)).toBeTruthy();
        expect(screen.getByRole('link', { name: messages.review })).toBeTruthy();
        expect(screen.getByRole('button', { name: resume })).toBeTruthy();
        expect(screen.getByRole('button', { name: catalogs[language].common.delete })).toBeTruthy();
        await fireEvent.click(screen.getByRole('button', { name: today }));
        expect(screen.getByText(messages.noMatches)).toBeTruthy();
        await fireEvent.click(screen.getByRole('button', { name: messages.all }));
        expect(screen.getByText(item.title)).toBeTruthy();
    });
    it('translates the transcript and tool log without changing its contents in ' + language, async () => {
        await locale.set(language);
        await waitLocale(language);
        api.getSession.mockResolvedValueOnce(item);
        render(Detail);
        expect(await screen.findByRole('heading', { name: conversation })).toBeTruthy();
        expect(screen.getByText('Keep my words')).toBeTruthy();
        expect(screen.getByText(messages.activeSession)).toBeTruthy();
        expect(screen.getByRole('button', { name: resume })).toBeTruthy();
        const audit = screen.getByRole('button', { name: new RegExp(messages.audit) });
        expect(audit.getAttribute('aria-expanded')).toBe('false');
        expect(audit.textContent).not.toMatch(/[{}]|agent\.history/);
        await fireEvent.click(audit);
        expect(audit.getAttribute('aria-expanded')).toBe('true');
        const table = within(screen.getByRole('table'));
        expect(table.getByText(messages.failed)).toBeTruthy();
        expect(table.getByText(messages.command)).toBeTruthy();
        expect(table.getByText('list')).toBeTruthy();
    });
}

it('changes language without losing a search or reloading the session list', async () => {
    await locale.set('en');
    api.getSessions.mockResolvedValueOnce([item, { ...item, id: 'second', title: 'Other' }]);
    render(History);
    await screen.findByText('2 sessions');
    await fireEvent.input(screen.getByRole('textbox'), { target: { value: 'Other' } });
    await locale.set('es');
    expect(await screen.findByText('1 sesión')).toBeTruthy();
    expect(screen.getByText('Other')).toBeTruthy();
    expect(screen.queryByText(item.title)).toBeNull();
    expect(api.getSessions).toHaveBeenCalledTimes(1);
});

it('keeps the session visible when deletion fails and displays the translated error', async () => {
    await locale.set('ca');
    api.getSessions.mockResolvedValueOnce([item]);
    api.deleteSession.mockRejectedValueOnce(new Error('Interrupted'));
    render(History);
    await fireEvent.click(await screen.findByRole('button', { name: ca.common.delete }));
    const dialog = await screen.findByRole('dialog');
    await fireEvent.click(within(dialog).getByRole('button', { name: ca.common.delete }));
    expect((await screen.findByRole('alert')).textContent).toContain(ca.agent.history.deleteError);
    expect(screen.getByText(item.title)).toBeTruthy();
    expect(api.deleteSession).toHaveBeenCalledWith(item.id);
});

it('offers a translated message on a failed detail read and changes it with the locale', async () => {
    await locale.set('eu');
    api.getSession.mockRejectedValueOnce(new Error('Internal service response'));
    render(Detail);
    expect((await screen.findByRole('alert')).textContent).toContain(eu.agent.history.loadError);
    await locale.set('ca');
    expect(await screen.findByText(ca.agent.history.loadError)).toBeTruthy();
    expect(screen.queryByText('Internal service response')).toBeNull();
    expect(api.getSession).toHaveBeenCalledTimes(1);
});

it('shows an archived session with an empty transcript and a plural tool count', async () => {
    await locale.set('es');
    api.getSession.mockResolvedValueOnce({
        ...item, status: 'archived', conversation: [],
        tool_audit: [item.tool_audit[0], { ...item.tool_audit[0], success: true }]
    });
    render(Detail);
    expect(await screen.findByText(es.agent.history.noMessages)).toBeTruthy();
    expect(screen.getByText(es.agent.history.archivedSession)).toBeTruthy();
    expect(screen.queryByRole('button', { name: es.agent.history.resume })).toBeNull();
    expect(screen.getByRole('button', { name: /2 llamadas.*1 error/ })).toBeTruthy();
});
