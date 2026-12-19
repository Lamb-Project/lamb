import { afterEach, beforeEach, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/svelte';
import '@testing-library/jest-dom/vitest';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';
import { apiFetch } from '$lib/services/apiClient';
import ChatInterface from './ChatInterface.svelte';

vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn(), apiAxios: {} }));
vi.mock('$lib/session/team', () => ({ workspace: null }));
const messages = {en, ca, es, eu};
for (const [code, data] of Object.entries(messages)) addMessages(code, data);
init({fallbackLocale:'en', initialLocale:'en'});
const chunk = 'data: {"choices":[{"delta":{"content":"An answer"}}]}\n\n';
const done = 'data: [DONE]\n\n';
let tail = done;
/** @type {{messages: {role:string, content:string}[]}[]} */
let requests;
beforeEach(async () => {
    await locale.set('en');
    tail = done;
    requests = [];
    vi.mocked(apiFetch).mockReset().mockImplementation(async (url, options) => {
        if (url === '/models') return Response.json({data:[{id:'teacher'}]});
        if (url.endsWith('/attachments')) return Response.json({enabled:false});
        if (url.startsWith('/chats?')) return Response.json({chats:[
            {id:'saved', title:'Saved chat', updated_at:1700000000, message_count:2}
        ]});
        if (url === '/chats/saved') return Response.json({id:'saved', title:'Saved chat', messages:[
            {id:'a', role:'user', content:'One question'},
            {id:'b', role:'assistant', content:'Partial response', interrupted:true}
        ]});
        if (url.endsWith('/completions')) {
            if (typeof options?.body !== 'string') throw new Error('Expected a plain chat request');
            requests.push(JSON.parse(options.body));
            return new Response(chunk + tail, {headers:{'Content-Type':'text/event-stream','X-Chat-Id':'new'}});
        }
        throw new Error('Unexpected request');
    });
});
afterEach(cleanup);

async function ask() {
    const field = screen.getByRole('textbox');
    await fireEvent.input(field, {target:{value:'More please'}});
    const form = field.closest('form');
    if (!form) throw new Error('Missing chat form');
    await fireEvent.submit(form);
    await waitFor(() => expect(field).toBeEnabled());
}

it.each(Object.entries(messages))('marks a reopened partial answer in %s without sending the label back',
    async (language, data) => {
        await locale.set(language);
        render(ChatInterface, {props:{assistantId:'7'}});
        await fireEvent.click(await screen.findByText('Saved chat'));
        expect(await screen.findByText(data.analytics.incompleteReply)).toBeVisible();
        expect(screen.getByText('Partial response')).toBeVisible();
        await ask();
        expect(requests[0].messages).toEqual([
            {role:'user',content:'One question'}, {role:'assistant',content:'Partial response'},
            {role:'user',content:'More please'}
        ]);
        expect(screen.getAllByText(data.analytics.incompleteReply)).toHaveLength(1);
    });

it.each([
    ['clean', done, false],
    ['finish', 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n', false],
    ['cut short', '', true],
    ['length', 'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n' + done, true],
    ['provider error', 'data: {"error":{"message":"private diagnostic"}}\n\n', true],
    ['partial final event', done + 'data: {"cho', true],
])('distinguishes a live reply ending with %s', async (_title, ending, interrupted) => {
    tail = ending;
    render(ChatInterface, {props:{assistantId:'7'}});
    await ask();
    expect(await screen.findByText('An answer')).toBeVisible();
    expect(!!screen.queryByText(en.analytics.incompleteReply)).toBe(interrupted);
    expect(screen.queryByText(/private diagnostic/)).toBeNull();
    expect(!!screen.queryByRole('alert')).toBe(interrupted);
});
