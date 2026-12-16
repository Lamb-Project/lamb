import '@testing-library/jest-dom/vitest';
import { vi, it, expect, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/svelte';
import { init, locale } from 'svelte-i18n';
import { apiFetch } from '$lib/services/apiClient';
import Editor from './KnowledgeFileEditor.svelte';
import Rebuild from './KnowledgeFileRebuild.svelte';

vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn() }));
const file = { id: '98', filename: 'Handbook.txt', status: 'completed', citation: 'Old reference', document_count: 7 };
beforeEach(() => {
    init({ fallbackLocale: 'en', initialLocale: 'en' });
    vi.resetAllMocks();
    Object.defineProperties(HTMLDialogElement.prototype, {
        showModal: { configurable: true, value() { this.open = true; } },
        close: { configurable: true, value() { this.open = false; } }
    });
});
afterEach(() => cleanup());

it.each([['en', 'Edit citation'], ['ca','Edita la citació'], ['es','Editar cita'], ['eu','Editatu aipamena']])(
    'opens the original citation and submits a conditional metadata edit in %s', async (language, edit) => {
        await locale.set(language);
        const onSaved = vi.fn();
        render(Editor, { kbId: '23', file, onSaved });
        await fireEvent.click(screen.getByRole('button', { name: edit }));
        const text = screen.getByRole('textbox');
        expect(text).toHaveValue(file.citation);
        await fireEvent.input(text, {target:{value:' New edition '}});
        vi.mocked(apiFetch).mockResolvedValue(Response.json({collection_id:23, file_id:98, chunks:7, citation:'New edition'}));
        await fireEvent.submit(screen.getByRole('dialog').querySelector('form')!);
        await waitFor(() => expect(onSaved).toHaveBeenCalledWith('New edition'));
        expect(apiFetch).toHaveBeenCalledWith('/knowledgebases/kb/23/files/98/metadata',expect.objectContaining({
            method:'PATCH', body:JSON.stringify({citation:'New edition',expected_citation:'Old reference'})
        }));
        expect(screen.queryByRole('dialog')).toBeNull();
    }
);
it('preserves the proposed change on a conflict, and allows clearing a citation', async () => {
    await locale.set('en');
    const onSaved = vi.fn();
    render(Editor, {kbId:'23',file,onSaved});
    await fireEvent.click(screen.getByRole('button', {name:'Edit citation'}));
    await fireEvent.input(screen.getByRole('textbox'),{target:{value:''}});
    vi.mocked(apiFetch).mockResolvedValue(new Response(null, {status:409}));
    await fireEvent.click(screen.getByRole('button',{name:'Save citation'}));
    await screen.findByRole('alert');
    expect(screen.getByRole('textbox')).toHaveValue('');
    expect(onSaved).not.toHaveBeenCalled();
    await fireEvent.click(screen.getByRole('button',{name:'Cancel'}));
    expect(screen.queryByRole('dialog')).toBeNull();
});
it('withholds the edit while a file is being indexed', () => {
    render(Editor, {kbId:'23',file:{...file,status:'processing'},onSaved:vi.fn()});
    expect(screen.queryByRole('button')).toBeNull();
});


const rebuild = { chunk_size: 1000, chunk_overlap: 80, expected_revision: '2026-12-14T11:00:00', splitter_type: 'RecursiveCharacterTextSplitter' };
it.each([['en', 'Rebuild passages'], ['ca','Regenera els fragments'], ['es','Regenerar fragmentos'], ['eu','Sortu pasarteak berriro']])(
    'edits the retained version and refreshes the list on success in %s', async (language, action) => {
        await locale.set(language);
        const onSaved = vi.fn();
        render(Rebuild, {kbId:'23',file:{...file,rebuild},onSaved});
        await fireEvent.click(screen.getByRole('button', {name:action}));
        expect(screen.getByRole('dialog')).toHaveAccessibleName(action);
        const [size,overlap] = screen.getAllByRole('spinbutton');
        expect(overlap).toHaveValue(80);
        await fireEvent.input(size, {target:{value:'80'}});
        expect(screen.getByRole('alert')).toBeInTheDocument();
        const form = screen.getByRole('dialog').querySelector('form')!;
        await fireEvent.submit(form);
        expect(apiFetch).not.toHaveBeenCalled();
        await fireEvent.input(size, {target:{value:'512'}});
        await fireEvent.change(screen.getByRole('combobox'), {target:{value:'CharacterTextSplitter'}});
        vi.mocked(apiFetch).mockResolvedValueOnce(new Response(null,{status:409}));
        await fireEvent.submit(form);
        expect(await screen.findByRole('alert')).toBeInTheDocument();
        expect(onSaved).not.toHaveBeenCalled();
        expect(size).toHaveValue(512);
        vi.mocked(apiFetch).mockResolvedValueOnce(Response.json({file_id:98,document_count:9}));
        await fireEvent.submit(form);
        await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
        expect(apiFetch).toHaveBeenLastCalledWith('/knowledgebases/kb/23/files/98/rebuild',expect.objectContaining({
            method:'POST',body:JSON.stringify({...rebuild,chunk_size:512,splitter_type:'CharacterTextSplitter'})
        }));
        expect(screen.queryByRole('dialog')).toBeNull();
        expect(rebuild.chunk_size).toBe(1000);
    }
);
it('does not offer rebuild for an unsupported source or older server', () => {
    render(Rebuild, {kbId:'23',file,onSaved:vi.fn()});
    expect(screen.queryByRole('button')).toBeNull();
});
