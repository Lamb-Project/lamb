import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, within } from '@testing-library/svelte';
vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn(), apiFetch: vi.fn() }));
vi.mock('$lib/config.js', () => ({ getConfig: () => ({ api: { lambServer: 'https://lamb.test' } }) }));
import { apiJson as request } from '$lib/services/apiClient';
const apiJson = vi.mocked(request);
import Page from './+page.svelte';

// Access design of 13 December 2026, decision 2: a key names the assistants it opens.
const assistants = [{ id: 7, name: 'Python tutor' }, { id: 9, name: 'Essay helper' }];
const key = { id: 1, key_prefix: 'lamb_ak_ab', label: 'judge', status: 'active', created_at: 1765600000,
              last_used_at: null, expires_at: null, assistant_ids: [9] };

describe('personal API keys', () => {
    beforeEach(() => { cleanup(); vi.resetAllMocks(); });

    it('makes a key for the assistants left ticked and shows what each key opens', async () => {
        apiJson.mockImplementation(async (path, options) => {
            if (path === '/api-keys/assistants') return assistants;
            if (path === '/api-keys' && !options) return [key];
            if (path === '/api-keys' && options?.method === 'POST')
                return { id: 2, api_key: 'lamb_ak_secretvalue', key_prefix: 'lamb_ak_cd', label: null, expires_at: null, assistant_ids: [7] };
            throw new Error('unexpected ' + path);
        });
        render(Page);
        const choices = within(await screen.findByRole('group', { name: 'Assistants this key opens' })).getAllByRole('checkbox');
        expect(choices).toHaveLength(2);
        for (const box of choices) expect(box).toBeChecked();
        expect(await screen.findByText('Essay helper', { selector: 'td' })).toBeInTheDocument();
        await fireEvent.click(screen.getByLabelText('Essay helper'));
        await fireEvent.click(screen.getByRole('button', { name: 'Create key' }));
        const sent = apiJson.mock.calls.find(([path, options]) => path === '/api-keys' && options?.method === 'POST');
        const body = sent?.[1]?.body;
        if (typeof body !== 'string') throw new Error('Missing JSON body');
        expect(JSON.parse(body)).toEqual({ label: null, expires_in_days: null, assistant_ids: [7] });
        expect(await screen.findByText('lamb_ak_secretvalue')).toBeInTheDocument();
    });

    it('allows retiring a personal key when the organization disables new ones', async () => {
        let retired = false;
        apiJson.mockImplementation(async (path, options) => {
            if (path === '/api-keys' && !options) return [{ ...key, status: retired ? 'revoked' : 'active' }];
            if (path === '/api-keys/assistants') throw new Error('API access is not enabled for this organization.');
            if (path === '/api-keys/1' && options?.method === 'DELETE') {
                retired = true;
                return null;
            }
            throw new Error('unexpected ' + path);
        });
        const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
        try {
            render(Page);
            const revoke = await screen.findByRole('button', { name: 'Revoke' });
            expect(screen.queryByRole('button', { name: 'Create key' })).not.toBeInTheDocument();
            expect(screen.getByText('judge')).toBeInTheDocument();
            await fireEvent.click(revoke);
            expect(await screen.findByText('Revoked')).toBeInTheDocument();
            expect(screen.queryByRole('button', { name: 'Revoke' })).not.toBeInTheDocument();
            expect(retired).toBe(true);
        } finally {
            confirm.mockRestore();
        }
    });

    it('offers no key when nothing is ticked', async () => {
        apiJson.mockImplementation(async (path) => (path === '/api-keys/assistants' ? assistants.slice(0, 1) : []));
        render(Page);
        await fireEvent.click(await screen.findByLabelText('Python tutor'));
        expect(screen.getByRole('button', { name: 'Create key' })).toBeDisabled();
    });
});
