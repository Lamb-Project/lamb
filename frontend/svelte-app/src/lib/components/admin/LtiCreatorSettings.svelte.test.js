import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import '@testing-library/jest-dom/vitest';
import { apiJson } from '$lib/services/apiClient';
import LtiCreatorSettings from './LtiCreatorSettings.svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';

addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });

vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));

const api = vi.mocked(apiJson);
const existing = { has_key: true, oauth_consumer_key: 'school', enabled: true, launch_url: 'https://course.invalid/launch' };
const empty = { has_key: false, enabled: false };
const endpoint = '/admin/org-admin/settings/lti-creator';
const key = () => screen.getByLabelText('OAuth Consumer Key');
const secret = () => screen.getByLabelText('OAuth Consumer Secret');
const button = (/** @type {string} */ name) => screen.getByRole('button', { name });
const open = () => screen.findByLabelText('Enable LTI Creator Access');
const update = () => button('Update LTI Settings');
const fill = (/** @type {HTMLElement} */ input, /** @type {string} */ value) =>
    fireEvent.input(input, { target: { value } });

describe('organization LTI Creator settings', () => {
    beforeEach(() => api.mockReset());
    afterEach(cleanup);

    it('loads the selected organization on mount and ignores secret data in the response', async () => {
        api.mockResolvedValueOnce({ ...existing, oauth_consumer_secret: 'never-display' });
        render(LtiCreatorSettings, { org: 'other & school' });
        await open();
        expect(api).toHaveBeenCalledWith(endpoint + '?org=other%20%26%20school',
            expect.objectContaining({ method:'GET', cache:'no-store' }));
        expect(key()).toHaveValue('school');
        expect(secret()).toHaveValue('');
        expect(secret()).toHaveAttribute('type','password');
        expect(document.body.innerHTML).not.toContain('never-display');
        expect(update()).toBeDisabled();
    });

    it('requires both fields to create, keeps the chosen activation state and clears the secret', async () => {
        api.mockResolvedValueOnce(empty).mockResolvedValueOnce({}).mockResolvedValueOnce(existing);
        render(LtiCreatorSettings);
        const enable = await open();
        expect(enable).not.toBeChecked();
        await fill(key(), 'school');
        await fireEvent.click(button('Create LTI Key'));
        expect(await screen.findByRole('alert')).toHaveTextContent('both');
        expect(api).toHaveBeenCalledTimes(1);
        await fireEvent.click(enable);
        await fill(secret(), 'example-value-only');
        await fireEvent.click(button('Show consumer secret'));
        expect(secret()).toHaveAttribute('type','text');
        await fireEvent.click(button('Create LTI Key'));
        expect(await screen.findByRole('status')).toHaveTextContent('saved');
        expect(api).toHaveBeenNthCalledWith(2, endpoint, {
            method:'PUT', body:JSON.stringify({ oauth_consumer_key:'school', oauth_consumer_secret:'example-value-only', enabled:true })
        });
        expect(secret()).toHaveValue('');
        expect(secret()).toHaveAttribute('type','password');
        expect(update()).toBeDisabled();
    });

    it('does not replace the secret on a toggle and disables new submissions while saving', async () => {
        const save = Promise.withResolvers();
        api.mockResolvedValueOnce(existing).mockReturnValueOnce(save.promise)
            .mockResolvedValueOnce({ ...existing, enabled: false });
        render(LtiCreatorSettings, { org:'course' });
        await fireEvent.click(await open());
        await fireEvent.click(update());
        expect(update()).toBeDisabled();
        expect(button('Delete LTI Key')).toBeDisabled();
        expect(api).toHaveBeenNthCalledWith(2, endpoint + '?org=course',
            { method:'PUT', body:JSON.stringify({ oauth_consumer_key:'school', enabled:false }) });
        save.resolve({});
        await screen.findByRole('status');
        expect(await open()).not.toBeChecked();
        expect(api).toHaveBeenCalledTimes(3);
    });

    it('deletes only the selected organization key and reloads the empty form', async () => {
        api.mockResolvedValueOnce(existing).mockResolvedValueOnce(null).mockResolvedValueOnce(empty);
        render(LtiCreatorSettings, { org:'demo' });
        await open();
        await fireEvent.click(button('Delete LTI Key'));
        expect(await screen.findByRole('status')).toHaveTextContent('deleted');
        expect(api).toHaveBeenNthCalledWith(2, endpoint + '?org=demo', {method:'DELETE'});
        expect(button('Create LTI Key')).toBeDisabled();
        expect(key()).toHaveValue('');
    });

    it('keeps unsaved changes on failure and does not report a successful save', async () => {
        api.mockResolvedValueOnce(existing).mockRejectedValueOnce(new Error('Already in use'));
        render(LtiCreatorSettings);
        await open();
        await fill(key(), 'try-again');
        await fireEvent.click(update());
        expect(await screen.findByRole('alert')).toHaveTextContent('Already in use');
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
        expect(update()).toBeEnabled();
        expect(key()).toHaveValue('try-again');
    });

    it('distinguishes a failed read from an empty organization and allows a retry', async () => {
        api.mockRejectedValueOnce(new Error('Unavailable')).mockResolvedValueOnce(existing);
        render(LtiCreatorSettings);
        expect(await screen.findByRole('alert')).toHaveTextContent('Unavailable');
        expect(screen.queryByLabelText('OAuth Consumer Key')).not.toBeInTheDocument();
        await fireEvent.click(button('Retry'));
        await open();
        expect(key()).toHaveValue('school');
    });

    it('discards late responses when the organization changes', async () => {
        const first = Promise.withResolvers();
        api.mockReturnValueOnce(first.promise).mockResolvedValueOnce({ ...existing, oauth_consumer_key:'two' });
        const { rerender } = render(LtiCreatorSettings, { org:'one' });
        await waitFor(() => expect(api).toHaveBeenCalledTimes(1));
        await rerender({ org:'two' });
        await open();
        first.resolve(existing);
        await tick();
        expect(key()).toHaveValue('two');
        expect(secret()).toHaveValue('');
        expect(api.mock.calls[0][1]?.signal?.aborted).toBe(true);
    });
});
