import { afterEach, beforeEach, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import { user } from '$lib/stores/userStore';
import { sidebarOpen, resetSidebar } from '$lib/stores/aacStore.svelte';
import Sidebar from './AacSidebar.svelte';
import History from '../../../routes/agent/history/+page.svelte';

const { sessions } = vi.hoisted(() => ({ sessions: vi.fn() }));
vi.mock('$lib/services/apiClient', () => ({
    apiFetch: vi.fn(),
    apiJson: vi.fn(/** @param {string} path */ path => path === '/aac/sessions'
        ? sessions() : Promise.resolve({reminders:[]}))
}));

addMessages('en', en);
addMessages('ca', ca);
init({ initialLocale: 'en', fallbackLocale: 'en' });

const openHistory = () => fireEvent.click(screen.getByRole('button', { name: 'History' }));
const row = { id: 'course-a', title: 'Geometry seminar', summary: 'Triangles' };
const empty = 'No saved conversations yet.';
const failure = en.aacSettings.historyLoadError;

beforeEach(async () => {
    await locale.set('en');
    user.setToken('teacher-one');
    sidebarOpen.set(true);
    render(Sidebar);
    await tick();
});

afterEach(() => {
    cleanup();
    resetSidebar();
    sessions.mockReset();
    localStorage.clear();
});

it('offers a translated retry instead of announcing an empty history or exposing a service error', async () => {
    sessions.mockRejectedValueOnce(new Error('private upstream detail')).mockResolvedValueOnce([]);
    await openHistory();
    expect(screen.queryByText(empty)).toBeNull();
    expect(screen.queryByText('private upstream detail')).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent(failure);
    await locale.set('ca');
    expect(screen.getByRole('alert')).toHaveTextContent(ca.aacSettings.historyLoadError);
    await fireEvent.click(screen.getByRole('button', {name: ca.aacSettings.retryHistory}));
    expect(screen.queryByRole('alert')).toBeNull();
    await locale.set('en');
    expect(screen.getByText(empty)).toBeTruthy();
    expect(sessions).toHaveBeenCalledTimes(2);
});

it('can leave failed history and reopen it without reloading the application', async () => {
    sessions.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce([row]);
    await openHistory();
    expect(screen.queryByRole('textbox')).toBeNull();
    await fireEvent.click(screen.getByRole('button', {name: en.common.back}));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole('heading', {name:'Work with LAMB LEGATUS'})).toBeTruthy();
    await openHistory();
    expect(screen.getByText(row.title)).toBeTruthy();
});

it('removes previously loaded rows when a refresh fails and keeps the search on retry', async () => {
    sessions.mockResolvedValueOnce([row]).mockRejectedValueOnce(new Error('offline'))
        .mockResolvedValueOnce([row, {id:'b', title:'Botany'}]);
    await openHistory();
    expect(screen.getByText(row.title)).toBeTruthy();
    await fireEvent.input(screen.getByRole('textbox'), {target:{value:'Triangles'}});
    await openHistory();
    expect(screen.queryByText(row.title)).toBeNull();
    await fireEvent.click(screen.getByRole('button', {name: en.aacSettings.retryHistory}));
    expect(screen.getByText(row.title)).toBeTruthy();
    expect(screen.queryByText('Botany')).toBeNull();
});

it.each([
    {bad: [null]}, {bad: {sessions:[]}}, {bad: [{id:' '}]},
    {bad: [{...row, updated_at:45}]}, {bad: [row, {...row, display_title:{}}]},
    {bad: [{...row, created_at:{}}]}, {bad: [{...row, title:12}]}
])('keeps the panel usable when a response is malformed ($bad)', async ({bad}) => {
    sessions.mockResolvedValueOnce(bad).mockResolvedValueOnce([row]);
    await openHistory();
    expect(screen.getByRole('alert')).toHaveTextContent(failure);
    expect(screen.queryByText(empty)).toBeNull();
    await fireEvent.click(screen.getByRole('button', {name: en.aacSettings.retryHistory}));
    expect(screen.getByText(row.title)).toBeTruthy();
});

it('uses the same response validation when a teacher opens the full history page', async () => {
    cleanup();
    sessions.mockResolvedValueOnce({data:[row]}).mockResolvedValueOnce([row]);
    render(History);
    expect(await screen.findByRole('alert')).toHaveTextContent(failure);
    await fireEvent.click(screen.getByRole('button', {name: en.aacSettings.retryHistory}));
    expect(await screen.findByRole('link', {name:row.title})).toBeTruthy();
    expect(sessions).toHaveBeenCalledTimes(2);
});

it.each([true, false])('ignores a superseded request (failed = %s)', async (failed) => {
    let finish = () => {};
    sessions.mockReturnValueOnce(new Promise((resolve, reject) => {
        finish = () => failed ? reject(new Error('late error')) : resolve([row]);
    })).mockResolvedValueOnce([{id:'b', title:'Botany'}]);
    await openHistory();
    await openHistory();
    finish();
    await tick();
    expect(screen.getByText('Botany')).toBeTruthy();
    expect(screen.queryByText(row.title)).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
});

it('clears rows and search on account change and discards results from the old teacher', async () => {
    let finish = () => {};
    sessions.mockResolvedValueOnce([row]).mockReturnValueOnce(new Promise(resolve => {
        finish = () => resolve([row]);
    })).mockResolvedValueOnce([{id:'b', title:'Botany'}]);
    await openHistory();
    await fireEvent.input(screen.getByRole('textbox'), {target:{value:'Triangles'}});
    await openHistory();
    user.setToken('teacher-two');
    sidebarOpen.set(true);
    await tick();
    expect(screen.queryByText(row.title)).toBeNull();
    expect(screen.queryByRole('textbox')).toBeNull();
    await openHistory();
    finish();
    await tick();
    expect(screen.getByRole('textbox')).toHaveValue('');
    expect(screen.getByText('Botany')).toBeTruthy();
    expect(screen.queryByText(row.title)).toBeNull();
});
