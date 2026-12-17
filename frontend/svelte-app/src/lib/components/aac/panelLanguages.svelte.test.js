import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { addMessages, init, locale } from 'svelte-i18n';
import { tick } from 'svelte';
import { get } from 'svelte/store';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';
import { activeTabId, sidebarOpen, resetSidebar } from '$lib/stores/aacStore.svelte';
import Sidebar from './AacSidebar.svelte';
import Execution from './AacExecution.svelte';
import SkillButton from './AacSkillButton.svelte';
import { createSession } from '$lib/services/aacService';
import { markWorkspaceDirty, clearWorkspaceDirty } from '$lib/services/frontendManage';

const { sessions, session, send } = vi.hoisted(() => ({
    sessions: vi.fn(), session: vi.fn(), send: vi.fn()
}));
vi.mock('$lib/services/aacService', () => ({
    getSession: session, getSessions: sessions, sendMessageStream: send,
    createSession: vi.fn(), attachFile: vi.fn(), sendMessage: vi.fn()
}));
vi.mock('$lib/services/learningScenarios', () => ({
    listScenarios: vi.fn(), selectedScenario: vi.fn().mockResolvedValue({scenario:null})
}));

const catalogues = {en, ca, es, eu};
for (const [language, messages] of Object.entries(catalogues)) addMessages(language, messages);
init({ initialLocale: 'en', fallbackLocale: 'en' });

afterEach(() => {
    cleanup();
    resetSidebar();
    sessions.mockReset();
    session.mockReset();
    send.mockReset();
});

/** @param {string} language */
async function openPanel(language) {
    await locale.set(language);
    sidebarOpen.set(true);
    render(Sidebar);
    await tick();
}

/** @param {string} name */
const button = (name) => screen.getByRole('button', {name});

describe('LEGATUS panel languages', () => {
    for (const [language, messages] of Object.entries(catalogues)) {
        const words = messages.legatusPanel;
        it('offers the same history and input controls in ' + language, async () => {
            expect(Object.keys(words).sort()).toEqual(Object.keys(en.legatusPanel).sort());
            for (const value of Object.values(words)) expect(value.trim()).not.toBe('');
            sessions.mockResolvedValue([{id: 'teacher-case', display_title: 'Seminari de botànica'}]);
            session.mockResolvedValue({conversation: [{role:'user', content:'Carrer de la Riera'}]});
            await openPanel(language);
            expect(screen.getByRole('heading', {name:words.welcome})).toBeTruthy();
            expect(button(words.start)).toBeTruthy();
            expect(button(words.newConversation)).toBeTruthy();
            expect(screen.getByRole('separator', {name:words.resize})).toBeTruthy();
            await fireEvent.click(button(words.history));
            await screen.findByRole('heading', {name:words.historyTitle});
            const search = screen.getByRole('textbox', {name:words.search});
            expect(search.getAttribute('placeholder')).toBe(words.search);
            await fireEvent.input(search, {target:{value:'Botànica'}});
            await fireEvent.click(await screen.findByRole('button', {name:'Seminari de botànica'}));
            await screen.findByText('Carrer de la Riera');
            expect(get(activeTabId)).toBe('teacher-case');
            const editor = screen.getByRole('textbox', {name:words.input});
            expect(editor.getAttribute('placeholder')).toBe(words.placeholder);
            expect(editor.getAttribute('title')).toBe(words.keyboard);
            expect(button(words.send)).toBeDisabled();
            expect(screen.getByTitle(words.toggleTheme)).toBeTruthy();
            await fireEvent.click(button(words.hide));
            expect(get(sidebarOpen)).toBe(false);
        });
    }

    it('explains why a report cannot open in the interface language', async () => {
        await locale.set('ca');
        const execution = {mode:'auto', task_id:'task', status:'completed', steps:[],
            reports:[{id:'report', title:'Saved report'}]};
        render(Execution, {sessionId:'session', language:'en', execution});
        markWorkspaceDirty(null);
        try {
            await fireEvent.click(button('Show me'));
            expect(await screen.findByRole('alert')).toHaveTextContent(ca.legatusPanel.unsavedResult);
            expect(screen.getByText('Saved report')).toBeTruthy();
        } finally {
            clearWorkspaceDirty(null);
        }
    });

    it('translates a launch in progress without changing the requested conversation language', async () => {
        await locale.set('es');
        let fail = () => {};
        vi.mocked(createSession).mockReturnValueOnce(new Promise((_, reject) => {
            fail = () => reject(new Error('Offline'));
        }));
        render(SkillButton, {skill:'inspect-activity', language:'Catalan'});
        await fireEvent.click(screen.getByRole('button'));
        expect(screen.getByText(es.legatusPanel.starting)).toBeTruthy();
        await locale.set('eu');
        expect(screen.getByText(eu.legatusPanel.starting)).toBeTruthy();
        expect(createSession).toHaveBeenCalledOnce();
        expect(createSession).toHaveBeenCalledWith(expect.objectContaining({context:{language:'Catalan'}}));
        fail();
        await screen.findByText('Offline');
    });

    it('updates labels without clearing a draft or changing a saved title', async () => {
        sessions.mockResolvedValue([{id: 'case-4', title: 'Field note'}]);
        session.mockResolvedValue({title:'Field note', conversation:[]});
        await openPanel('ca');
        await fireEvent.click(button(ca.legatusPanel.openHistory));
        await fireEvent.click(await screen.findByRole('button', {name:'Field note'}));
        const editor = screen.getByRole('textbox', {name:ca.legatusPanel.input});
        await waitFor(() => expect(editor).toBeEnabled());
        await fireEvent.input(editor, {target:{value:'Què és la llibertat de càtedra?'}});
        await locale.set('eu');
        await tick();
        expect(screen.getByRole('textbox', {name:eu.legatusPanel.input})).toBe(editor);
        expect(editor).toHaveValue('Què és la llibertat de càtedra?');
        expect(screen.getByTitle('Field note')).toBeTruthy();
        expect(get(activeTabId)).toBe('case-4');
        expect(button(eu.legatusPanel.send)).toBeEnabled();
        expect(send).not.toHaveBeenCalled();
    });

    it('shows a pending action and stop warning in the selected language', async () => {
        sessions.mockResolvedValue([{id:'case-5', title:'Text'}]);
        session.mockResolvedValue({conversation:[]});
        const words = es.legatusPanel;
        await openPanel('es');
        await fireEvent.click(button(words.history));
        await fireEvent.click(await screen.findByRole('button', {name:'Text'}));
        const editor = screen.getByRole('textbox', {name:words.input});
        await waitFor(() => expect(editor).toBeEnabled());
        send.mockImplementationOnce((id, text, chunk, done, error, progress, signal) => {
            progress({status:'preferences', advanced_mode:true});
            progress({status:'tool_done', command:'lamb assistant update 8', success:true, awaiting_user_confirmation:true});
            return new Promise(resolve => signal.addEventListener('abort', resolve, {once:true}));
        });
        await fireEvent.input(editor, {target:{value:'Editar'}});
        await fireEvent.click(button(words.send));
        await screen.findByText(words.reviewing);
        expect(screen.getByText(words.needsApproval + ' lamb assistant update 8')).toBeTruthy();
        expect(screen.queryByText(words.completed + ': lamb assistant update 8')).toBeNull();
        await fireEvent.click(button(words.stopResponse));
        await screen.findByText(words.stopNotice);
    });
});
