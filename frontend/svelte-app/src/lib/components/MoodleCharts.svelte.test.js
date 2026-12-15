import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor, within } from '@testing-library/svelte';
import { locale } from '$lib/i18n';
vi.mock('$lib/i18n', async () => ({locale:(await import('svelte-i18n')).locale}));
vi.mock('$lib/services/apiClient', () => ({apiJson:vi.fn(), apiFetch:vi.fn()}));
vi.mock('$lib/services/aacService', () => ({createSession:vi.fn()}));
vi.mock('$app/navigation', () => ({goto:vi.fn()}));
vi.mock('$lib/session/takeover', () => ({takeoverReturn:vi.fn()}));
import { takeoverReturn } from '$lib/session/takeover';
import { goto } from '$app/navigation';
vi.mock('$lib/stores/aacStore.svelte', async () => {const {writable}=await import('svelte/store');return {showSession:vi.fn(),sidebarBusy:writable(false)};});
import { apiJson } from '$lib/services/apiClient';
import { createSession } from '$lib/services/aacService';
import { showSession, sidebarBusy } from '$lib/stores/aacStore.svelte';
import { workspaceText } from '$lib/utils/moodleChartWorkspaceText';
import MoodleCharts from './MoodleCharts.svelte';
const item = {chart_id:'saved',title:'Submissions',course_id:7,course_name:'Synthetic course',as_of:'2026-09-22T12:00:00Z',timezone:'UTC'};
const detail = {...item,language:'en',rows:[],coverage:{complete:true,assignments_read:0,assignments_found:0}};
beforeEach(() => {
    cleanup();
    vi.resetAllMocks();
    locale.set('en');
    sidebarBusy.set(false);
    vi.mocked(apiJson).mockResolvedValue({items:[item], next_offset:null});
    vi.mocked(createSession).mockResolvedValue({
        id:'new', title:'Saved chart', status:'active', assistant_id:null,
        skill:'moodle-triage', conversation:[],
        created_at:'2026-10-01T10:00:00Z', updated_at:'2026-10-01T10:00:00Z'
    });
});
it.each(['en','es','ca','eu'])('lists saved evidence with a dated link in %s', async language => {
    locale.set(language);render(MoodleCharts);
    await screen.findByText('Synthetic course');
    expect(screen.getByRole('link')).toHaveAttribute('href','/moodle?tab=charts&chart=saved');
    expect(screen.getByText(workspaceText(language).list)).toBeInTheDocument();
    expect(document.querySelector('time')).toHaveAttribute('datetime',item.as_of);
    expect(apiJson).toHaveBeenCalledWith('/moodle/charts?offset=0');
});
it('opens a new chart-bound conversation without sending a question or refreshing Moodle', async () => {
    vi.mocked(apiJson).mockImplementation(async path => path.includes('?offset=')?{items:[item],next_offset:null}:detail);
    render(MoodleCharts,{chartId:'saved'});
    await waitFor(()=>expect(screen.getByRole('button',{name:workspaceText('en').ask})).toBeEnabled());
    await fireEvent.click(screen.getByRole('button',{name:workspaceText('en').ask}));
    await waitFor(()=>expect(showSession).toHaveBeenCalledWith('new','Saved chart'));
    expect(createSession).toHaveBeenCalledWith({skill:'moodle-triage',chartId:'saved'});
    expect(screen.queryByRole('dialog')).toBeNull();
});
it('does not replace a busy conversation', async () => {
    sidebarBusy.set(true);vi.mocked(apiJson).mockRejectedValue(Error('no data'));
    render(MoodleCharts,{chartId:'saved'});
    expect(screen.getByRole('button',{name:workspaceText('en').ask})).toBeDisabled();
    expect(createSession).not.toHaveBeenCalled();
});
it('supports an empty library and paginated authorized metadata', async () => {
    vi.mocked(apiJson).mockResolvedValueOnce({items:[],next_offset:20}).mockResolvedValueOnce({items:[item],next_offset:null});
    render(MoodleCharts);
    await screen.findByText(workspaceText('en').empty);
    await fireEvent.click(screen.getByRole('button',{name:workspaceText('en').more}));
    await screen.findByText('Synthetic course');
    expect(apiJson).toHaveBeenLastCalledWith('/moodle/charts?offset=20');
});
it('does not present failed listing as an empty library', async () => {
    vi.mocked(apiJson).mockRejectedValue(Error('private server detail'));render(MoodleCharts);
    await screen.findByRole('alert');
    expect(screen.queryByText(workspaceText('en').empty)).toBeNull();
    expect(screen.queryByText('private server detail')).toBeNull();
});


function setupRemoval(fail = false) {
    Object.defineProperties(HTMLDialogElement.prototype, {
        showModal: {configurable:true,value() { this.open = true; }},
        close: {configurable:true,value() { this.open = false; }}
    });
    let exists = true;
    vi.mocked(apiJson).mockImplementation(async (path,options) => {
        if (path.includes('?offset=')) return {items:exists?[item]:[],next_offset:null};
        if (options?.method === 'DELETE') {
            if (fail) throw new Error('private upstream message');
            exists = false;
        }
        return exists ? detail : {chart_id:'saved',status:'deleted'};
    });
}
it.each(['en','es','ca','eu'])('confirms exact chart, course and time, supports cancel and clears chart actions in %s', async language => {
    locale.set(language);
    const t = workspaceText(language);
    setupRemoval();
    render(MoodleCharts,{chartId:'saved'});
    const remove = await screen.findByRole('button',{name:t.remove});
    await fireEvent.click(remove);
    const dialog = screen.getByRole('dialog',{name:t.question});
    expect(dialog).toHaveTextContent(item.title);
    expect(dialog).toHaveTextContent(item.course_name);
    expect(dialog.querySelector('time')).toHaveAttribute('datetime',item.as_of);
    await fireEvent.click(screen.getByRole('button',{name:t.cancel}));
    expect(vi.mocked(apiJson).mock.calls.filter(call => call[1]?.method === 'DELETE')).toHaveLength(0);
    await fireEvent.click(remove);
    await fireEvent.click(within(dialog).getByRole('button',{name:t.remove}));
    await waitFor(()=>expect(goto).toHaveBeenCalledWith('/moodle?tab=charts',{replaceState:true}));
    expect(apiJson).toHaveBeenCalledWith('/moodle/charts/saved',{method:'DELETE'});
    expect(screen.queryByRole('button',{name:t.ask})).toBeNull();
    expect(screen.queryByRole('button',{name:t.remove})).toBeNull();
    expect(screen.queryByText(item.course_name)).toBeNull();
    expect(await screen.findByText(t.empty)).toBeInTheDocument();
    expect(createSession).not.toHaveBeenCalled();
});
it('keeps the original and the confirmation visible after a failed delete', async () => {
    setupRemoval(true);
    render(MoodleCharts,{chartId:'saved'});
    const t = workspaceText('en');
    await fireEvent.click(await screen.findByRole('button',{name:t.remove}));
    await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button',{name:t.remove}));
    expect(await screen.findByRole('alert')).toHaveTextContent(t.failed);
    expect(screen.getByRole('dialog')).not.toHaveTextContent('private upstream');
    expect(goto).not.toHaveBeenCalled();
    expect(document.querySelector('[data-saved-chart]')).toBeInTheDocument();
});
it('reopening a deleted link is terminal with no retry, Ask or second delete', async () => {
    vi.mocked(apiJson).mockImplementation(async path => path.includes('?offset=')?{items:[],next_offset:null}:{chart_id:'saved',status:'deleted'});
    render(MoodleCharts,{chartId:'saved'});
    const t = workspaceText('en');
    await screen.findByText(t.removed);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByRole('button',{name:t.ask})).toBeNull();
    expect(screen.queryByRole('button',{name:t.remove})).toBeNull();
    expect(vi.mocked(apiJson).mock.calls).toHaveLength(2);
});


it('does not offer deletion to support staff acting for the owner', async () => {
    setupRemoval();
    vi.mocked(takeoverReturn).mockReturnValue({token:'fixture',userData:{}});
    render(MoodleCharts,{chartId:'saved'});
    await waitFor(()=>expect(screen.getByRole('button',{name:workspaceText('en').ask})).toBeEnabled());
    expect(document.querySelector('[data-delete-chart]')).toBeNull();
});
