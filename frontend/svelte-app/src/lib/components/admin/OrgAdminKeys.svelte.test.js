import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, within } from '@testing-library/svelte';
vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));
import { apiJson as request } from '$lib/services/apiClient';
const apiJson = vi.mocked(request);
import OrgAdminKeys from './OrgAdminKeys.svelte';

// Access design of 13 December 2026, decision 3: an administrator's key names its assistants and expires.
const assistants = [{ id: 4, name: 'Grader' }, { id: 6, name: 'Tutor' }];
const key = { id: 3, origin: 'org_admin', key_prefix: 'lamb_ak_x1', label: 'old app', status: 'active', created_at: 1765600000,
              created_by: 2, expires_at: 1, last_used_at: null, revoked_at: null, assistant_ids: [6] };

describe('keys for applications', () => {
    beforeEach(() => { cleanup(); vi.resetAllMocks(); });

    it('issues a key for the ticked assistants with an expiry and shows the secret once', async () => {
        apiJson.mockResolvedValueOnce({ assistants, keys: [key] });
        render(OrgAdminKeys, { orgSlug: 'fixture-org' });
        const row = await screen.findByText('old app');
        const keyRow = row.closest('tr');
        if (!keyRow) throw new Error('Missing key row');
        expect(within(keyRow).getByText('Tutor')).toBeInTheDocument();
        expect(within(keyRow).getByText('Expired')).toBeInTheDocument();
        const create = screen.getByRole('button', { name: 'Issue key' });
        expect(create).toBeDisabled();                                          // nothing ticked yet
        await fireEvent.click(screen.getByLabelText('Grader'));
        await fireEvent.input(screen.getByLabelText(/Expires after/), { target: { value: '400' } });
        expect(create).toBeDisabled();                                          // more than a year
        await fireEvent.input(screen.getByLabelText(/Expires after/), { target: { value: '30' } });
        apiJson.mockResolvedValueOnce({ ...key, id: 5, api_key: 'lamb_ak_shownonce', assistant_ids: [4] });
        apiJson.mockResolvedValueOnce({ assistants, keys: [key] });
        await fireEvent.click(create);
        expect(apiJson).toHaveBeenNthCalledWith(2, '/admin/org-admin/keys?org=fixture-org', { method: 'POST',
            body: JSON.stringify({ label: null, assistant_ids: [4], expires_in_days: 30 }) });
        expect(await screen.findByText('lamb_ak_shownonce')).toBeInTheDocument();
    });
});
