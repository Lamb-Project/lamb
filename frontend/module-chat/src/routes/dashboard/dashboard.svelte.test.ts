import '@testing-library/jest-dom/vitest';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { tick } from 'svelte';
import { initI18n, locale, waitLocale } from '$lib/i18n.js';
import Dashboard from './+page.svelte';

vi.mock('$app/stores', async () => {
    const { writable } = await import('svelte/store');
    return { page: writable({ url: new URL('http://localhost/m/chat/dashboard?token=demo&resource_link_id=lab%20A%26B') }) };
});

const info = { is_owner: true, can_manage: true, identify_chat_originator: true, chat_visibility_enabled: true,
    activity_name: 'Laboratory', org_name: 'School', owner_name: 'Teacher' };
const stats = { assistants: [1, 2].map(id => ({
    id, name: 'Tutor ' + id, chat_count: 21, message_count: 21
})), total_students: 21, total_chats: 42, total_messages: 42, active_last_7d: 1 };

const calls: URL[] = [];
const feedback = (value: unknown, status = 200) =>
    new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });

it('shows the frozen page labels without opening a transcript', async () => {
    serve(route => route === 'chats' ? feedback({ total: 1, chats: [{
        ...chat(1), assigned_pages: [
            { alias: 'exercises', number: 7, title: 'Equilibrium', revision: 3 },
            { alias: 'rules', number: 2, title: 'Lab safety', revision: 9 }
        ]
    }] }) : undefined);
    render(Dashboard);
    expect(await screen.findByText('exercises · Page 7 · Equilibrium · Revision 3')).toBeInTheDocument();
    expect(screen.getByText('rules · Page 2 · Lab safety · Revision 9')).toBeInTheDocument();
    expect(calls.some(u => u.pathname.endsWith('/session-1'))).toBe(false);
});

it('shows the names of the assistants without the number of the account', async () => {
    const names = ['12_Tutor', '12_Lab', '15_Lab'];
    serve((route) => route === 'stats' ? feedback({ ...stats, assistants: names.map((name, id) => (
        { id, name, chat_count: 1, message_count: 1 })) })
        : route === 'chats' ? feedback({ chats: [{ ...chat(1), assistant_name: '12_Tutor' }], total: 1 }) : undefined);
    render(Dashboard);
    // The card, the filter and the conversation.
    await waitFor(() => expect(screen.getAllByText('Tutor')).toHaveLength(3));
    // Two equal names keep it.
    expect(screen.getAllByText('12_Lab')).toHaveLength(2);
    expect(screen.queryByText('Lab')).not.toBeInTheDocument();
});

function chat(n: number) {
    return { chat_id: 'session-' + n, title: 'Topic ' + n, student_name: 'Example name',
        assistant_name: 'Tutor 1', message_count: 1, updated_at: 1700000000 };
}

type Fixture = (route: string, url: URL, signal: AbortSignal) => Response | Promise<Response> | undefined;
function serve(custom?: Fixture) {
    vi.stubGlobal('fetch', vi.fn(async (address: string, init: { signal: AbortSignal }) => {
        const url = new URL(address, 'http://localhost');
        calls.push(url);
        const route = url.pathname.replace('/lamb/v1/lti/dashboard/', '');
        const result = custom?.(route, url, init.signal);
        if (result) return result;
        const second = url.searchParams.get('page') === '2';
        const rows = second ? [21] : Array.from({ length: 20 }, (_, i) => i + 1);
        switch (route) {
            case 'info': return feedback(info);
            case 'stats': return feedback(stats);
            case 'students': return feedback({ students: rows.map(i => ({ name: 'Learner ' + i,
                access_count: 1, first_access: 1700000000, last_access: 1700000000 })), total: 21 });
            case 'chats': return feedback({ chats: rows.map(chat), total: 21 });
            default: return feedback({ student_name: 'Example name', messages: [
                { role: 'user', content: 'Test question' },
                { role: 'assistant', content: 'Checked reply', interrupted: true, attachment_count: 1 }
            ] });
        }
    }));
}

beforeEach(async () => {
    calls.length = 0;
    initI18n();
    await locale.set('en');
    await waitLocale();
});
afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});

it('loads each list once, keeps the activity intact and pages both independently', async () => {
    serve();
    render(Dashboard);
    expect(await screen.findByText('Topic 20')).toBeInTheDocument();
    expect(await screen.findByText('Learner 20')).toBeInTheDocument();
    expect(calls.filter(u => u.pathname.endsWith('/chats'))).toHaveLength(1);
    const students = screen.getByRole('navigation', { name: 'Student Access Log' });
    const chats = screen.getByRole('navigation', { name: 'Chat Transcripts' });
    await fireEvent.click(within(students).getByRole('button', { name: 'Next page' }));
    expect(await screen.findByText('Learner 21')).toBeInTheDocument();
    expect(screen.getByText('Topic 20')).toBeInTheDocument();
    await fireEvent.click(within(chats).getByRole('button', { name: 'Next page' }));
    expect(await screen.findByText('Topic 21')).toBeInTheDocument();
    expect(screen.getAllByText('21–21 of 21')).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: 'Next page' }).every(b => b.hasAttribute('disabled'))).toBe(true);
    await fireEvent.click(screen.getAllByRole('button', { name: 'Previous page' })[1]);
    expect(await screen.findByText('Topic 1')).toBeInTheDocument();
    expect(screen.getByText('Learner 21')).toBeInTheDocument();
    for (const url of calls) expect(url.searchParams.get('resource_link_id')).toBe('lab A&B');
    expect(new URL(screen.getByRole<HTMLAnchorElement>('link', {name:'Open Chat'}).href)
        .searchParams.get('resource_link_id')).toBe('lab A&B');
});

it('does not request suppressed lists or offer a disabled control for changing an old activity', async () => {
    serve(route => route === 'info' ? feedback({ ...info,
        identify_chat_originator: false, chat_visibility_enabled: false, is_owner: false, can_manage: false }) : undefined);
    render(Dashboard);
    await screen.findByText('Transcript review is disabled');
    expect(calls).toHaveLength(2);
    expect(screen.queryByText('Student Access Log')).toBeNull();
    expect(screen.queryByText('Manage')).toBeNull();
    expect(screen.queryByText('Export CSV')).toBeNull();
    expect(screen.queryByText('Enable in settings')).toBeNull();
});

it('an anonymous dashboard displays neither the roster nor student names in a transcript', async () => {
    serve(route => route === 'info' ? feedback({ ...info, identify_chat_originator: false }) : undefined);
    render(Dashboard);
    await fireEvent.click(await screen.findByText('Topic 1'));
    await screen.findByText('Checked reply');
    expect(screen.queryByText('Example name')).toBeNull();
    expect(calls.some(u => u.pathname.endsWith('/students'))).toBe(false);
    expect(screen.getByText('Incomplete reply')).toBeInTheDocument();
    expect(screen.getByText(/Attached files/)).toBeInTheDocument();
});

it('keeps a failed access log separate from chats and retries its current page', async () => {
    let fail = true;
    serve((route, url) => route === 'students' && url.searchParams.get('page') === '2' && fail ?
        feedback({ detail: 'fixture' }, 503) : undefined);
    render(Dashboard);
    await screen.findByText('Learner 1');
    await fireEvent.click(screen.getAllByRole('button', { name: 'Next page' })[0]);
    await screen.findByText('Could not load student access.');
    expect(screen.queryByText(/No students/)).toBeNull();
    expect(screen.getByText('Topic 1')).toBeInTheDocument();
    fail = false;
    await fireEvent.click(screen.getByText('Try again'));
    await screen.findByText('Learner 21');
    expect(calls.filter(url => url.pathname.endsWith('/info'))).toHaveLength(1);
});

it('recovers from malformed chat pages and a failed transcript without inventing an empty result', async () => {
    let failPage = true;
    let failDetail = true;
    serve(route => {
        if (route === 'chats' && failPage) return feedback({ total: 0 });
        if (route === 'chats/session-1' && failDetail) return feedback({}, 503);
    });
    render(Dashboard);
    await screen.findByText('Could not load chats for this selection.');
    expect(screen.queryByText(/No chat transcripts/)).toBeNull();
    failPage = false;
    await fireEvent.click(screen.getByText('Try again'));
    await fireEvent.click(await screen.findByText('Topic 1'));
    await screen.findByText('Could not load this transcript.');
    expect(screen.queryByText(/No messages/)).toBeNull();
    failDetail = false;
    await fireEvent.click(screen.getByText('Try again'));
    await screen.findByText('Checked reply');
    expect(calls.filter(url => url.pathname.endsWith('/chats/session-1'))).toHaveLength(2);
});

it('cancels a slow filter and preserves the newer selection and CSV scope', async () => {
    let finish!: (response: Response) => void;
    let oldSignal: AbortSignal | undefined;
    serve((route, url, signal) => {
        if (route !== 'chats') return;
        const filter = url.searchParams.get('assistant_id');
        if (filter === '1') {
            oldSignal = signal;
            return new Promise(resolve => { finish = resolve; });
        }
        if (filter === '2') return feedback({ chats: [chat(75)], total: 1 });
    });
    render(Dashboard);
    await screen.findByText('Topic 1');
    const select = screen.getByRole('combobox', { name: 'Filter by assistant' });
    await fireEvent.change(select, {target: { value: '1' }});
    await fireEvent.change(select, {target: { value: '2' }});
    await screen.findByText('Topic 75');
    expect(oldSignal?.aborted).toBe(true);
    finish(feedback({ chats: [chat(99)], total: 1 }));
    await tick();
    const csv = new URL(screen.getByRole<HTMLAnchorElement>('link', { name: 'Export CSV' }).href);
    expect(csv.searchParams.get('assistant_id')).toBe('2');
    expect(csv.searchParams.has('page')).toBe(false);
    expect(screen.queryByText('Topic 99')).toBeNull();
    expect(select).toHaveValue('2');
});

it('recovers from a lost summary and refuses to display response data as an error message', async () => {
    let fail = true;
    serve(route => route === 'info' && fail ? feedback({detail: 'private fixture'}, 503) : undefined);
    render(Dashboard);
    await screen.findByText('Dashboard unavailable');
    expect(screen.queryByText('private fixture')).toBeNull();
    expect(calls).toHaveLength(2);
    fail = false;
    await fireEvent.click(screen.getByText('Try again'));
    await screen.findByText('Topic 1');
});

it.each([
    ['es', 'Registro de acceso del alumnado', 'Transcripciones de los chats', '1 mensaje'],
    ['ca', "Registre d'accés de l'alumnat", 'Transcripcions dels xats', '1 missatge'],
    ['eu', 'Ikasleen sarbide-erregistroa', 'Txaten transkripzioak', '1 mezu']
])('uses the %s labels and formats counts after the locale loads', async (lang, log, title, count) => {
    await locale.set(null);
    serve();
    render(Dashboard);
    await locale.set(lang);
    await waitLocale();
    expect(await screen.findByText(log)).toBeInTheDocument();
    expect(screen.getByText(title)).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText((_text, el) =>
        el?.tagName === 'DIV' && [...el.childNodes].some(n => n.nodeType === 3 && n.textContent?.trim() === count)
    ).length).toBeGreaterThan(0));
});
