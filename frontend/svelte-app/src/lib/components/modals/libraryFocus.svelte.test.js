import { afterEach, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, within } from '@testing-library/svelte';
import { tick } from 'svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import Create from './CreateLibraryModal.svelte';
import Import from './ImportModal.svelte';
import Confirmation from './ConfirmationModal.svelte';
import { createLibrary } from '$lib/services/libraryService';

vi.mock('$lib/services/libraryService', () => ({
    createLibrary: vi.fn(), importUrl: vi.fn(), importYouTube: vi.fn(), importLibrary: vi.fn(),
}));

addMessages('en', en);
init({ fallbackLocale: 'en', initialLocale: 'en' });

function opener() {
    const button = document.createElement('button');
    button.dataset.fixture = 'opener';
    document.body.appendChild(button);
    button.focus();
    return button;
}

afterEach(() => {
    cleanup();
    document.querySelectorAll('[data-fixture="opener"]').forEach(node => node.remove());
    vi.resetAllMocks();
});

for (const kind of ['create', 'import']) {
    for (const exit of ['Escape', 'Cancel', 'backdrop']) {
        it(kind + ' traps both tab directions and returns to the opener on ' + exit, async () => {
            const trigger = opener();
            if (kind === 'create') await render(Create).component.open();
            else await render(Import).component.open('5');
            const dialog = screen.getByRole('dialog');
            expect(dialog).toHaveAccessibleName();
            expect(dialog).toHaveAttribute('aria-modal','true');
            expect(document.activeElement?.id).toBe(kind === 'create' ? 'lib-name' : 'import-url');
            const first = /** @type {HTMLElement} */ (dialog.querySelector('input,button'));
            const last = /** @type {HTMLElement} */ (dialog.querySelector('button[type=submit]'));
            first.focus();
            await fireEvent.keyDown(first, { key:'Tab', shiftKey:true });
            expect(last).toHaveFocus();
            await fireEvent.keyDown(last, { key:'Tab' });
            expect(first).toHaveFocus();
            trigger.focus();
            expect(dialog.contains(document.activeElement)).toBe(true);
            if (exit === 'Escape') await fireEvent.keyDown(dialog,{key: 'Escape'});
            if (exit === 'Cancel') await fireEvent.click(within(dialog).getByRole('button',{name:'Cancel'}));
            if (exit === 'backdrop') await fireEvent.click(dialog);
            expect(screen.queryByRole('dialog')).toBeNull();
            expect(trigger).toHaveFocus();
        });
    }
}

it('restores focus on a successful create and releases the focus guard', async () => {
    const trigger = opener();
    await render(Create).component.open();
    const dialog = screen.getByRole('dialog');
    const input = dialog.querySelector('input');
    const form = dialog.querySelector('form');
    if (!input || !form) throw new Error('Missing library form');
    await fireEvent.input(input, { target: {value:'Course sources'} });
    vi.mocked(createLibrary).mockResolvedValueOnce({
        id:'c', name:'Course sources', description:'', organization_id:1, owner_user_id:1,
        is_shared:false, item_count:0, created_at:1, updated_at:1,
    });
    await fireEvent.submit(form);
    await tick();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(trigger).toHaveFocus();
    expect(opener()).toHaveFocus();
});

it('focuses Cancel on a library deletion and restores the trigger on Escape', async () => {
    const trigger = opener();
    render(Confirmation,{ isOpen:true, title:'Delete library', confirmText:'Delete', cancelText:'Cancel',
        returnFocus:trigger });
    await tick();
    const dialog = screen.getByRole('dialog', { name:'Delete library' });
    const cancel = within(dialog).getByRole('button', { name:'Cancel' });
    expect(cancel).toHaveFocus();
    await fireEvent.keyDown(cancel,{key:'Tab'});
    expect(within(dialog).getByRole('button',{name:'Delete'})).toHaveFocus();
    await fireEvent.keyDown(dialog,{key:'Escape'});
    expect(trigger).toHaveFocus();
});

it('keeps focus inside while saving, then permits a retry after failure', async () => {
    const trigger = opener();
    await render(Create).component.open();
    const dialog = screen.getByRole('dialog');
    const form = dialog.querySelector('form');
    const input = dialog.querySelector('input');
    if (!input || !form) throw new Error('Missing library form');
    await fireEvent.input(input, { target:{value:'Pending'} });
    /** @type {() => void} */
    let refuse = () => { throw new Error('Creation was never submitted'); };
    vi.mocked(createLibrary).mockImplementationOnce(() => new Promise((resolve,reject) => {
        refuse = () => reject(new Error('Please try again'));
    }));
    await fireEvent.submit(form);
    await tick();
    expect(input).toBeDisabled();
    await fireEvent.keyDown(document,{ key:'Tab' });
    expect(dialog).toHaveFocus();
    await fireEvent.keyDown(dialog,{ key:'Escape' });
    expect(dialog).toBeInTheDocument();
    refuse();
    expect(await screen.findByRole('alert')).toHaveTextContent('Please try again');
    await fireEvent.keyDown(dialog,{key:'Tab'});
    expect(input).toHaveFocus();
    await fireEvent.keyDown(input,{key:'Escape'});
    expect(trigger).toHaveFocus();
});
