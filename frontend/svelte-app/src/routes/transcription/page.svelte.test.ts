import '@testing-library/jest-dom/vitest';
import { vi, it, expect, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/svelte';
import { init } from 'svelte-i18n';
import { apiJson, apiFetch } from '$lib/services/apiClient';
import Page from './+page.svelte';

vi.mock('$lib/services/apiClient', () => ({apiJson:vi.fn(),apiFetch:vi.fn()}));
const campus = {id:'local',label:'Campus',destination:'http://campus.test/',revision:'revision1',formats:['wav'],max_bytes:1000};
beforeEach(() => {
    init({fallbackLocale:'en',initialLocale:'en'});
    vi.resetAllMocks();
    vi.mocked(apiJson).mockResolvedValue({providers:[campus]});
});
afterEach(() => cleanup());
const button = (name:string) => screen.getByRole('button',{name});
const file = (name='a.wav', size=48) => new File([new Uint8Array(size)],name);
async function select(item:File) {
    await fireEvent.change(await screen.findByLabelText('Recording'),{target:{files:[item]}});
}
it('has no upload form if the organization has no service', async () => {
    vi.mocked(apiJson).mockResolvedValue({providers:[]});
    render(Page);
    expect(await screen.findByText(/No transcription/)).toBeVisible();
    expect(screen.queryByLabelText('Recording')).toBeNull();
    expect(apiFetch).not.toHaveBeenCalled();
});
it('checks the container and actual size locally before submitting', async () => {
    render(Page);
    for(const input of [file('a',12),file('a.mp3'),file('a.wav',1001),file('a.wav',0)]) {
        await select(input);
        expect(button('Send and transcribe')).toBeDisabled();
        expect(screen.getByRole('alert')).toBeVisible();
    }
    await select(file('A.WAV'));
    expect(button('Send and transcribe')).toBeEnabled();
    expect(apiFetch).not.toHaveBeenCalled();
});
it('shows only its own error and requires a fresh destination after a conflict', async () => {
    render(Page);
    vi.mocked(apiFetch).mockResolvedValue(new Response('private key in diagnostics',{status:409}));
    await select(file());
    await fireEvent.submit(button('Send and transcribe').closest('form')!);
    expect(await screen.findByRole('alert')).toHaveTextContent('service changed');
    expect(screen.queryByText(/private key/)).toBeNull();
    expect(button('Send and transcribe')).toBeDisabled();
    await fireEvent.click(button('Reload services'));
    await screen.findByLabelText('Recording');
    expect(button('Send and transcribe')).toBeDisabled();
});
it('retiring a request ignores late results and allows a new submission', async () => {
    render(Page);
    let resolve!: (value:Response) => void;
    vi.mocked(apiFetch).mockImplementationOnce(()=>new Promise<Response>(done=>resolve=done))
        .mockResolvedValueOnce(Response.json({text:'second'}));
    const input = file();
    await select(input);
    await fireEvent.submit(button('Send and transcribe').closest('form')!);
    const [url,options] = vi.mocked(apiFetch).mock.calls[0];
    expect(url).toBe('/transcription/local?kind=wav');
    expect(options).toMatchObject({method:'POST',body:input,headers:{'X-Transcription-Revision':'revision1'}});
    await fireEvent.click(button('Stop waiting'));
    expect((options as RequestInit).signal?.aborted).toBe(true);
    await fireEvent.submit(button('Send and transcribe').closest('form')!);
    const transcript = await screen.findByRole('textbox');
    expect(transcript).toHaveValue('second');
    resolve(Response.json({text:'late'}));
    await waitFor(()=>expect(transcript).toHaveValue('second'));
    await fireEvent.click(button('Clear and start again'));
    expect(screen.queryByRole('textbox')).toBeNull();
});
