import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { get } from 'svelte/store';
vi.mock('$lib/services/aacService', () => ({createSession: vi.fn()}));
import { createSession } from '$lib/services/aacService';
import { activeTabId, sidebarBusy, resetSidebar } from '$lib/stores/aacStore.svelte';
import Button from './AdminSessionButton.svelte';

describe('human-selected administrative context', () => {
    beforeEach(() => { cleanup(); resetSidebar(); vi.resetAllMocks(); });
    it('sends the selected organization and opens only the authorized session returned by the server', async () => {
        vi.mocked(createSession).mockResolvedValue({id: 'admin-session', title: 'Science administration',
            assistant_id: null, status: 'active', skill: '', created_at: '', updated_at: '', conversation: []});
        render(Button, {mode: 'org-admin', org: 'science'});
        await fireEvent.click(screen.getByRole('button'));
        await waitFor(() => expect(get(activeTabId)).toBe('admin-session'));
        expect(createSession).toHaveBeenCalledWith({administration: {mode: 'org-admin', org: 'science'}});
    });
    it('keeps installation context unscoped until an explicit organization is selected', async () => {
        vi.mocked(createSession).mockResolvedValue({id: 'installation', title: 'Installation administration',
            assistant_id: null, status: 'active', skill: '', created_at: '', updated_at: '', conversation: []});
        render(Button, {mode: 'admin'});
        await fireEvent.click(screen.getByRole('button'));
        await waitFor(() => expect(get(activeTabId)).toBe('installation'));
        expect(createSession).toHaveBeenCalledWith({administration: {mode: 'admin'}});
    });
    it('shows an authorization refusal without opening a session', async () => {
        vi.mocked(createSession).mockRejectedValue(new Error('Administrative access is no longer available'));
        render(Button, {mode: 'admin'});
        await fireEvent.click(screen.getByRole('button'));
        expect((await screen.findByRole('alert')).textContent).toContain('no longer available');
        expect(get(activeTabId)).toBeNull();
    });
    it('cannot switch conversations while a turn is running', () => {
        sidebarBusy.set(true);
        render(Button, {mode: 'admin'});
        expect(screen.getByRole('button').hasAttribute('disabled')).toBe(true);
        expect(createSession).not.toHaveBeenCalled();
    });
});
