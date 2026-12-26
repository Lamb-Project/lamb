import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import KnowledgeBaseSelector from '$lib/components/assistants/components/KnowledgeBaseSelector.svelte';
import KnowledgeBasesList from '$lib/components/KnowledgeBasesList.svelte';
import { user } from '$lib/stores/userStore';
import KnowledgeBaseView from './KnowledgeBaseView.svelte';
import OldKnowledgeBase from './OldKnowledgeBase.svelte';

const api = vi.hoisted(() => ({ request: vi.fn(), get: vi.fn() }));
vi.mock('$lib/services/apiClient', async (original) => ({ ...(await original()), apiAxios: api }));
vi.mock('$lib/session/team', async (original) => ({ ...(await original()), activeToken: () => 'token' }));
addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });

const text = en.knowledge;
const settings = { passage_bytes: 1200, embedding: { provider: 'openai', model: 'small' } };
/** @param {string} id @param {string} status @param {string | null} [problem] */
const row = (id, status, problem = null) => ({ item_id: id, library_id: 'lib', title: `Text ${id}`, status, problem, passage_count: 2 });
const kb = (more = {}) => ({ id: 'kb-1', name: 'Biology', description: '', is_owner: true, can_modify: true, is_shared: false,
    shared_by: null, settings, documents: [], rebuild: null, ...more });
/** @type {Record<string, any>} */
let answers;
/** @param {string} method @param {string} path */
const sent = (method, path) => api.request.mock.calls.filter(([c]) => c.method === method && c.url.endsWith(path)).map(([c]) => c.data);

beforeEach(() => {
    answers = {};
    api.request.mockImplementation(async ({ method, url }) => {
        const found = answers[`${method} ${url.split('/knowledgebases/kb/')[1]}`];
        if (found instanceof Error) throw found;
        return { data: found };
    });
    api.get.mockImplementation(async (url) => ({ data: url.endsWith('/libraries') ? { libraries: [{ id: 'lib', name: 'Notes' }] } : answers[url.split('/creator')[1]] }));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.resetAllMocks(); });

it('explains what happens to each document and follows those being prepared', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    answers['get kb-1'] = kb({ documents: [row('a', 'ready'), row('b', 'failed', 'not_configured'), row('c', 'failed', 'new_reason'), row('d', 'processing')] });
    render(KnowledgeBaseView, { kbId: 'kb-1' });
    expect(await screen.findByText(text.problem.not_configured)).toBeInTheDocument();
    expect(screen.getByText(text.problem.other)).toBeInTheDocument();
    answers['get kb-1'] = kb({ documents: [row('d', 'ready')] });
    await vi.advanceTimersByTimeAsync(3000);
    await waitFor(() => expect(screen.queryByText(text.status.processing)).toBeNull());
    const calls = api.request.mock.calls.length;
    await vi.advanceTimersByTimeAsync(9000);
    expect(api.request.mock.calls).toHaveLength(calls);
});

it('says that a corrected document is being updated, and lets the teacher try again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    answers['get kb-1'] = kb({ documents: [{ ...row('a', 'ready'), update: 'running' }] });
    render(KnowledgeBaseView, { kbId: 'kb-1' });
    expect(await screen.findByText(text.updating)).toBeInTheDocument();
    answers['get kb-1'] = kb({ documents: [{ ...row('a', 'ready', 'unavailable'), update: 'failed' }] });
    await vi.advanceTimersByTimeAsync(3000);
    expect(await screen.findByText(new RegExp(text.updateFailed))).toHaveTextContent(text.problem.unavailable);
    await fireEvent.click(screen.getByRole('button', { name: en.knowledgeBases.list.retry }));
    await waitFor(() => expect(sent('post', '/documents')).toEqual([{ library_id: 'lib', item_ids: ['a'] }]));
});

it('adds the chosen documents of a Library and offers only what is missing', async () => {
    answers['get kb-1'] = kb({ documents: [row('a', 'ready')] });
    render(KnowledgeBaseView, { kbId: 'kb-1' });
    api.get.mockImplementation(async (url) => ({ data: url.endsWith('/items')
        ? { total: 3, items: [{ id: 'a', title: 'Here', status: 'ready' }, { id: 'b', title: 'New', status: 'ready' }, { id: 'c', title: 'Broken', status: 'failed' }] }
        : { libraries: [{ id: 'lib', name: 'Notes' }] } }));
    await fireEvent.change(await screen.findByLabelText(text.library), { target: { value: 'lib' } });
    await fireEvent.click(await screen.findByLabelText('New'));
    expect(screen.queryByLabelText('Here')).toBeNull();
    expect(screen.queryByLabelText('Broken')).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: text.addButton }));
    await waitFor(() => expect(sent('post', 'kb-1/documents')).toEqual([{ library_id: 'lib', item_ids: ['b'] }]));
});

it('removes a document only after confirmation', async () => {
    answers['get kb-1'] = kb({ documents: [row('a', 'ready')] });
    render(KnowledgeBaseView, { kbId: 'kb-1' });
    await fireEvent.click(await screen.findByRole('button', { name: `${text.remove}: Text a` }));
    expect(sent('delete', 'documents/a')).toHaveLength(0);
    await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: text.remove }));
    await waitFor(() => expect(sent('delete', 'kb-1/documents/a')).toHaveLength(1));
});

it('lets a colleague read and ask, and nothing else', async () => {
    answers['get kb-1'] = kb({ is_owner: false, can_modify: false, shared_by: 'Ada', documents: [row('a', 'ready')] });
    answers['post kb-1/query'] = { results: [{ similarity: 0.9, data: 'Cells divide.', metadata: { title: 'Text a', first_page: 3, last_page: 3 } }] };
    render(KnowledgeBaseView, { kbId: 'kb-1' });
    await fireEvent.input(await screen.findByLabelText(text.question), { target: { value: 'Cells?' } });
    await fireEvent.click(screen.getByRole('button', { name: text.search }));
    expect(await screen.findByText('Cells divide.')).toBeInTheDocument();
    expect(screen.getAllByRole('button')).toHaveLength(1);
});

it('shows a rebuild while the current passages stay in use', async () => {
    answers['get kb-1'] = kb({ documents: [row('a', 'ready')], rebuild: { settings, documents: [row('a', 'failed', 'unavailable')] } });
    render(KnowledgeBaseView, { kbId: 'kb-1' });
    expect(await screen.findByText(/Preparing again: 0 of 1/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: text.rebuild })).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: en.knowledgeBases.list.retry }));
    await waitFor(() => expect(sent('post', 'kb-1/documents')).toEqual([{ library_id: 'lib', item_ids: ['a'] }]));
    await fireEvent.click(screen.getByRole('button', { name: text.cancelRebuild }));
    await waitFor(() => expect(sent('delete', 'kb-1/rebuild')).toHaveLength(1));
});

it('offers the new ones, and an old one only to take it out', async () => {
    const ownedKnowledgeBases = [{ id: '7', name: 'Old', legacy: true }, { id: '8', name: 'Another', legacy: true }, { id: 'kb-1', name: 'New', legacy: false }];
    const view = render(KnowledgeBaseSelector, { selectedRagProcessor: 'context_aware_rag', ownedKnowledgeBases, selectedKnowledgeBases: ['7'] });
    const recent = () => screen.getByRole('checkbox', { name: 'New' });
    expect(screen.queryByRole('checkbox', { name: /Another/ })).toBeNull();
    await fireEvent.click(screen.getByRole('checkbox', { name: /Old/ }));
    expect(screen.queryByRole('checkbox', { name: /Old/ })).toBeNull();
    expect(recent()).toBeEnabled();
    await view.rerender({ selectedRagProcessor: 'simple_rag' });
    expect(recent()).toBeDisabled();
    expect(screen.getByText(text.needsContextAware)).toBeInTheDocument();
});

it('lists the new ones when the old KB Server is down', async () => {
    user.login({ token: 'token', email: 'ada@example.org', name: 'Ada' });
    answers['/knowledgebases/user'] = { kb_server_available: false, knowledge_bases: [{ id: 'kb-1', name: 'Biology', legacy: false, is_owner: true }] };
    answers['/knowledgebases/shared'] = { knowledge_bases: [] };
    render(KnowledgeBasesList);
    expect(await screen.findByRole('button', { name: 'Biology' })).toBeInTheDocument();
    expect(screen.getByText(text.oldServerDown)).toBeInTheDocument();
});

it('reads one of the old KB Server, asks it and deletes a file only after confirmation', async () => {
    const files = [{ id: '3', filename: 'notes.md', citation: 'Unit 1', file_url: 'http://kb.test//static/notes.md' }];
    answers['get 7'] = { id: '7', name: 'Physics', description: 'Old', is_owner: true, shared_by: null, files };
    answers['post 7/query'] = { results: [{ similarity: 1, data: 'Force is mass times acceleration.', metadata: { filename: 'notes.md' } }] };
    render(OldKnowledgeBase, { kbId: '7', tab: 'query' });
    expect(await screen.findByRole('link', { name: 'notes.md' })).toHaveAttribute('href', 'http://kb.test/static/notes.md');
    expect(screen.getByText(text.legacyHelp)).toBeInTheDocument();
    expect(document.querySelector('[data-aac-resource="kb"][data-aac-id="7"][data-aac-tab="query"]')).not.toBeNull();
    await fireEvent.input(screen.getByLabelText(text.question), { target: { value: 'Newton' } });
    await fireEvent.click(screen.getByRole('button', { name: text.search }));
    expect(await screen.findByText('Force is mass times acceleration.')).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: 'Delete: notes.md' }));
    expect(sent('delete', '7/files/3')).toHaveLength(0);
    answers['get 7'] = { ...answers['get 7'], files: [] };
    await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(sent('delete', '7/files/3')).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole('link', { name: 'notes.md' })).toBeNull());
});

it('offers a colleague no way to delete the files of an old one', async () => {
    answers['get 7'] = { id: '7', name: 'Physics', description: '', is_owner: false, shared_by: 'Ana',
        files: [{ id: '3', filename: 'notes.md', citation: '', file_url: '' }] };
    render(OldKnowledgeBase, { kbId: '7' });
    expect(await screen.findByText('notes.md')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Delete: notes.md' })).toBeNull();
});
