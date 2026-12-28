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
        if (url === '/chats/saved?figures=true') return Response.json({id:'saved', title:'Saved chat', messages:[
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

it('shows the figures of a reopened answer and forgets them in a new chat', async () => {
    const code = '3fa9c21b77d0';
    const usual = vi.mocked(apiFetch).getMockImplementation();
    URL.createObjectURL = vi.fn(() => 'blob:http://localhost/one');
    URL.revokeObjectURL = vi.fn();
    vi.mocked(apiFetch).mockImplementation(async (url, options) => {
        if (url === '/chats/saved?figures=true') return Response.json({id:'saved', title:'Saved chat', messages:[
            {id:'b', role:'assistant', content:`See ![A wheel](figure:${code}) and ![A mill](figure:000000000000)`,
                figures:[{code, source:'Mills, p. 2'}, {code:'000000000000', source:'Gone'}]}
        ]});
        if (url === `/chats/saved/figures/${code}`) return new Response('picture');
        if (url.includes('/figures/')) return new Response('', {status:404});
        return usual?.(url, options) ?? Response.error();
    });
    render(ChatInterface, {props:{assistantId:'7'}});
    await fireEvent.click(await screen.findByText('Saved chat'));
    const picture = await screen.findByAltText('A wheel');
    expect(picture).toHaveAttribute('src', 'blob:http://localhost/one');
    // The words of a figure that no longer opens stay.
    expect(picture.closest('p')).toHaveTextContent('See (Mills, p. 2) and [A mill]');
    await ask();
    expect(requests[0]).toMatchObject({show_figures:true, chat_id:'saved'});
    await fireEvent.click(screen.getByRole('button', {name:/^\W*new$/i}));
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:http://localhost/one');
});

it('reads the figures of a new answer when it is complete', async () => {
    const code = '3fa9c21b77d0';
    const usual = vi.mocked(apiFetch).getMockImplementation();
    URL.createObjectURL = vi.fn(() => 'blob:http://localhost/two');
    URL.revokeObjectURL = vi.fn();
    const content = `Look: ![A wheel](figure:${code})`;
    vi.mocked(apiFetch).mockImplementation(async (url, options) => {
        if (url.endsWith('/completions')) return new Response(
            'data: ' + JSON.stringify({choices:[{delta:{content}}]}) + '\n\n' + done,
            {headers:{'Content-Type':'text/event-stream','X-Chat-Id':'new'}});
        if (url === '/chats/new?figures=true') return Response.json({id:'new', title:'New', messages:[
            {id:'b', role:'assistant', content, figures:[{code, source:'Mills'}]}]});
        if (url === `/chats/new/figures/${code}`) return new Response('picture');
        return usual?.(url, options) ?? Response.error();
    });
    render(ChatInterface, {props:{assistantId:'7'}});
    await ask();
    expect(await screen.findByAltText('A wheel')).toHaveAttribute('src', 'blob:http://localhost/two');
});

it('waits for a click before requesting the cited file with the Creator session', async () => {
    const code = '3fa9c21b77d0';
    const usual = vi.mocked(apiFetch).getMockImplementation();
    const read = vi.fn(() => new Response('', {status:404}));
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    vi.mocked(apiFetch).mockImplementation(async (url, options) => {
        if (url === '/chats/saved?figures=true') return Response.json({id:'saved', title:'Saved chat', messages:[
            {id:'b', role:'assistant', content:'[Wheel](document:' + code + ')',
                documents:[{code, source:'Mills, p. 7'}]}]});
        if (url === '/chats/saved/documents/' + code) return read();
        return usual?.(url, options) ?? Response.error();
    });
    try {
        render(ChatInterface, {props:{assistantId:'7'}});
        await fireEvent.click(await screen.findByText('Saved chat'));
        const link = await screen.findByRole('link', {name:'Wheel'});
        expect(read).not.toHaveBeenCalled();
        await fireEvent.click(link);
        expect(read).toHaveBeenCalledTimes(1);
        expect(await screen.findByRole('alert')).toHaveTextContent('This document is unavailable.');
    } finally { open.mockRestore(); }
});
