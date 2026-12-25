import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import LibraryDetail from './LibraryDetail.svelte';

const { getLibrary, getItems } = vi.hoisted(() => ({ getLibrary: vi.fn(), getItems: vi.fn() }));
vi.mock('$lib/services/libraryService', async (original) => ({ ...(await original()), getLibrary, getItems }));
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
});
