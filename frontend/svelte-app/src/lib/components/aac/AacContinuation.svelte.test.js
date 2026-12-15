import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen,waitFor} from '@testing-library/svelte';
import {tick} from 'svelte';
import {get} from 'svelte/store';
import {addMessages,init,locale} from 'svelte-i18n';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';
import {resetSidebar,activeTabId,startupSessions} from '$lib/stores/aacStore.svelte';
import Panel from './AacContinuation.svelte';

const {preview,confirm,list} = vi.hoisted(() => ({preview:vi.fn(),confirm:vi.fn(),list:vi.fn()}));
vi.mock('$lib/services/aacService', () => ({
    previewContinuation:preview, confirmContinuation:confirm, getSessions:list
}));
const messages = {en,ca,es,eu};
for (const [key,words] of Object.entries(messages)) addMessages(key,words);
init({fallbackLocale:'en',initialLocale:'en'});

const props = {sessionId:'old', recovery:'new_conversation', previousId:'', draft:false};
const review = {revision:'verified', source_id:'old', ui_language:'eu', effective_language:'es',
    mode:'auto', assistant_id:42, learning_scenario_id:'scenario',scenario_revision:7,chart_id:'saved',
    unavailable_selections:[], unavailable_references:1,pending_in_original:true,
    references:[{read_command:'lamb result read saved-id'}]};
const open = () => fireEvent.click(screen.getByRole('button',{name:en.aacSettings.freshReview}));

beforeEach(async () => {
    vi.resetAllMocks();
    await locale.set('en');
    preview.mockResolvedValue(review);
    confirm.mockResolvedValue({source_id:'old',id:'new'});
    // Emulate native dialog visibility only in the component test DOM.
    const element = Object.getPrototypeOf(document.createElement('dialog'));
    Object.defineProperties(element, {
        showModal:{configurable:true,value() { this.setAttribute('open',''); }},
        close:{configurable:true,value() { this.removeAttribute('open'); }}
    });
});
afterEach(() => {
    cleanup();
    resetSidebar();
});

describe('fresh conversation review', () => {
    it.each(Object.entries(messages))('presents the reviewed selection and omissions in %s without sending work',async (lang, words) => {
        await locale.set(lang);
        const t = words.aacSettings;
        render(Panel,props);
        await fireEvent.click(screen.getByRole('button',{name:t.freshReview}));
        const modal = await screen.findByRole('dialog',{name:t.freshReview});
        expect(modal).toHaveTextContent('Euskara → Español');
        expect(modal).toHaveTextContent('scenario · v7');
        expect(modal).toHaveTextContent('lamb result read saved-id');
        expect(modal).toHaveTextContent(t.pendingInOriginal);
        expect(modal).toHaveTextContent(t.missingSources.replace('{count}','1'));
        await fireEvent.click(screen.getByRole('button',{name:t.stayHere}));
        expect(confirm).not.toHaveBeenCalled();
        expect(get(activeTabId)).toBeNull();
    });

    it('sends only the reviewed revision, waits for another review after a conflict and never starts a skill',async () => {
        render(Panel,props);
        confirm.mockRejectedValueOnce(new Error('stale'));
        await open();
        await fireEvent.click(await screen.findByRole('button',{name:en.aacSettings.freshConfirm}));
        expect(await screen.findByRole('alert')).toHaveTextContent(en.aacSettings.confirmFailed);
        expect(screen.queryByRole('button',{name:en.aacSettings.freshConfirm})).toBeNull();
        expect(get(activeTabId)).toBeNull();
        preview.mockResolvedValue({...review,revision:'updated'});
        await fireEvent.click(screen.getByRole('dialog').querySelector('.primary') ?? document.body);
        await fireEvent.click(await screen.findByRole('button',{name:en.aacSettings.freshConfirm}));
        expect(confirm).toHaveBeenLastCalledWith('old','updated',expect.any(AbortSignal));
        expect(get(activeTabId)).toBe('new');
        expect(get(startupSessions).size).toBe(0);
    });

    it('ignores a late confirmation after leaving the conversation',async () => {
        const pending = Promise.withResolvers();
        confirm.mockReturnValue(pending.promise);
        const panel = render(Panel,props);
        await open();
        const button = await screen.findByRole('button',{name:en.aacSettings.freshConfirm});
        await fireEvent.click(button);
        expect(button).toBeDisabled();
        panel.unmount();
        expect(confirm.mock.calls[0][2].aborted).toBe(true);
        pending.resolve({source_id:'old',id:'new'});
        await tick();
        expect(get(activeTabId)).toBeNull();
    });

    it('prevents dropping a draft and only returns to an active original',async () => {
        const panel = render(Panel,{...props,previousId:'source',draft:true});
        const back = screen.getByRole('button',{name:en.aacSettings.returnOriginal});
        expect(back).toBeDisabled();
        expect(screen.getByRole('button',{name:en.aacSettings.freshReview})).toBeDisabled();
        await panel.rerender({...props,previousId:'source'});
        list.mockResolvedValueOnce([]);
        await fireEvent.click(back);
        expect(await screen.findByRole('alert')).toHaveTextContent(en.aacSettings.returnFailed);
        list.mockResolvedValue([{id:'source',title:'Previous'}]);
        await fireEvent.click(back);
        await waitFor(()=>expect(get(activeTabId)).toBe('source'));
    });

    it('keeps output guidance distinct and offers no replay',() => {
        render(Panel,{...props,recovery:'shorter_answer'});
        expect(screen.getByText(en.aacSettings.shorterAnswer)).toBeVisible();
        expect(screen.queryByRole('button')).toBeNull();
    });
});
