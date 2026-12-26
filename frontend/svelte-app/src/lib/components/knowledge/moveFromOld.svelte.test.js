import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import MoveFromOld from './MoveFromOld.svelte';

const api = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock('$lib/services/apiClient', async (original) => ({ ...(await original()), apiAxios: api }));
vi.mock('$lib/session/team', async (original) => ({ ...(await original()), activeToken: () => 'token' }));
addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });

const text = en.knowledge.move;
/** @param {string} status @param {object} [more] */
const file = (status, more = {}) => ({ id: '1', filename: 'rivers.md', status, problem: null, ...more });
/** @param {object} source @param {object} [more] */
const move = (source, more = {}) => ({ legacy: true, to_copy: 0, can_switch: false, missing: false, can_go_back: false,
    sources: [{ kind: 'kb', id: '7', name: 'Physics', problem: null, new_kb_id: null, ...source }], ...more });
/** @type {Record<string, any[]>} */
let answers;
const sent = () => api.request.mock.calls.map(([call]) => [call.method, call.url.split('/creator')[1], call.data]);

beforeEach(() => {
    answers = {};
    api.request.mockImplementation(async ({ method, url }) => {
        const found = answers[`${method} ${url.split('/creator')[1]}`];
        return { data: found.length > 1 ? found.shift() : found[0] };
    });
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.resetAllMocks(); });

it('copies, waits, changes the assistant and offers the way back', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const left = move({ files: [file('waiting')], to_copy: 1, waiting: 1 }, { to_copy: 1 });
    const preparing = move({ files: [file('pending')], new_kb_id: 'new', waiting: 1 });
    const done = move({ files: [file('ready', { note: ['saved_text'] }), file('failed', { id: '2', problem: 'Lost' })], new_kb_id: 'new', ready: 1, failed: 1 },
        { can_switch: true, missing: true });
    answers = { 'get /assistant/3/move': [left, done], 'post /assistant/3/move/prepare': [left, preparing],
        'post /assistant/3/move/switch': [{ ...move({}), legacy: false, sources: [], can_go_back: true }], 'post /assistant/3/move/back': [left] };
    const onchanged = vi.fn();
    render(MoveFromOld, { kind: 'assistant', id: 3, onchanged });
    await fireEvent.click(await screen.findByRole('button', { name: text.prepare }));
    expect(await screen.findByText(text.waiting)).toBeInTheDocument();
    expect(sent().filter(([method]) => method === 'post')).toHaveLength(2);
    expect(screen.queryByRole('button', { name: text.switch })).toBeNull();
    await vi.advanceTimersByTimeAsync(3000);
    expect(await screen.findByText(text.note.saved_text)).toBeInTheDocument();
    expect(screen.getByText('Lost')).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: text.switch }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(text.confirmMissing)).toBeInTheDocument();
    await fireEvent.click(within(dialog).getByRole('button', { name: text.switch }));
    expect(await screen.findByText(text.moved)).toBeInTheDocument();
    expect(sent().at(-1)).toEqual(['post', '/assistant/3/move/switch', { accept_missing: true }]);
    expect(onchanged).toHaveBeenCalledTimes(1);
    await fireEvent.click(screen.getByRole('button', { name: text.back }));
    await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: text.back }));
    await waitFor(() => expect(onchanged).toHaveBeenCalledTimes(2));
});

it('shows nothing for an assistant without old material, and says who has to act', async () => {
    answers = { 'get /assistant/3/move': [{ ...move({}), legacy: false, sources: [] }] };
    const { container } = render(MoveFromOld, { kind: 'assistant', id: 3 });
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(container.textContent?.trim()).toBe('');
    cleanup();
    answers = { 'get /assistant/4/move': [move({ problem: 'colleague', owner_name: 'Ada' })] };
    render(MoveFromOld, { kind: 'assistant', id: 4 });
    expect(await screen.findByText(/It belongs to Ada/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
    cleanup();
    const source = { owner_name: 'Ada', new_kb_id: 'new', ready: 1, failed: 2 };
    answers = { 'get /assistant/5/move': [move(source, { can_switch: true, missing: true })] };
    render(MoveFromOld, { kind: 'assistant', id: 5 });
    expect(await screen.findByText(/could not be moved: 2. Ada can try/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: text.switch })).toBeInTheDocument();
});

it('keeps asking while a document is being prepared', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const working = move({ files: [file('processing')], new_kb_id: 'new', waiting: 1 });
    answers = { 'get /assistant/3/move': [working, working, move({ files: [file('ready')], new_kb_id: 'new', ready: 1 }, { can_switch: true })] };
    render(MoveFromOld, { kind: 'assistant', id: 3 });
    expect(await screen.findByText(new RegExp(en.knowledge.status.processing))).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: text.switch })).toBeNull();
    await vi.advanceTimersByTimeAsync(3000);
    await vi.advanceTimersByTimeAsync(3000);
    expect(await screen.findByRole('button', { name: text.switch })).toBeInTheDocument();
});

it('copies a knowledge base without touching any assistant', async () => {
    const source = { id: '7', name: 'Physics', new_kb_id: null, files: [file('waiting')], to_copy: 1, waiting: 1 };
    answers = { 'get /knowledgebases/kb/7/move': [source], 'post /knowledgebases/kb/7/move': [{ ...source, new_kb_id: 'new', files: [file('ready')], to_copy: 0, waiting: 0 }] };
    render(MoveFromOld, { kind: 'kb', id: '7' });
    await fireEvent.click(await screen.findByRole('button', { name: text.prepare }));
    expect(await screen.findByRole('link', { name: text.open })).toHaveAttribute('href', expect.stringContaining('id=new'));
    expect(screen.queryByRole('button', { name: text.switch })).toBeNull();
});
