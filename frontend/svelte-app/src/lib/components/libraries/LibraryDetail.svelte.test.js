import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import LibraryDetail from './LibraryDetail.svelte';

const { getLibrary, getItems, getUses } = vi.hoisted(() => ({ getLibrary: vi.fn(), getItems: vi.fn(), getUses: vi.fn() }));
vi.mock('$lib/services/libraryService', async (original) => ({ ...(await original()), getLibrary, getItems, getUses }));
addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });
afterEach(() => { cleanup(); vi.resetAllMocks(); });

it('tells the teacher why a document failed, and only then', async () => {
    getLibrary.mockResolvedValue({ id: 'lib', name: 'Biology', organization_id: 7, is_owner: true });
    getItems.mockResolvedValue({ total: 3, items: [
        { id: 'a', title: 'Scan', source_type: 'file', status: 'failed', problem: 'no_text' },
        { id: 'b', title: 'Odd', source_type: 'file', status: 'failed', problem: 'something_new' },
        { id: 'c', title: 'Good', source_type: 'file', status: 'ready', problem: null },
    ] });
    render(LibraryDetail, { libraryId: 'lib' });
    expect(await screen.findByText(en.libraries.problem.no_text)).toBeInTheDocument();
    expect(screen.getAllByText(en.libraries.problem.other)).toHaveLength(1);
    expect(screen.queryByText(en.libraries.problem.damaged)).toBeNull();
    // LEGATUS says that a page is open only when it finds this.
    expect(document.querySelector('[data-aac-resource="library"][data-aac-id="lib"][data-aac-tab="files"]')).not.toBeNull();
});

it('says which knowledge bases lose the document before it is deleted', async () => {
    getLibrary.mockResolvedValue({ id: 'lib', name: 'Biology', organization_id: 7, is_owner: true });
    getItems.mockResolvedValue({ total: 1, items: [{ id: 'a', title: 'Cells', source_type: 'file', status: 'ready' }] });
    getUses.mockResolvedValueOnce({ knowledge_bases: ['First year'], others: 2 }).mockRejectedValueOnce(new Error('off'));
    render(LibraryDetail, { libraryId: 'lib' });
    const remove = await screen.findByRole('button', { name: /^Delete/ });
    await fireEvent.click(remove);
    const dialog = screen.getByRole('dialog');
    await vi.waitFor(() => expect(dialog).toHaveTextContent('lose its content: First year. 2 knowledge bases of colleagues'));
    expect(getUses).toHaveBeenCalledWith('lib', 'a');
    await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await fireEvent.click(remove);
    await vi.waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent(en.libraries.uses.unknown));
});
