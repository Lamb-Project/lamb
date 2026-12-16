import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/svelte';
const people = vi.hoisted(() => ({ role: 'user' }));
vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));
vi.mock('$lib/stores/userStore', async () => {
    const { readable } = await import('svelte/store');
    return { user: readable({ isLoggedIn: true, data: { get role() { return people.role; } } }) };
});
import { apiJson as request } from '$lib/services/apiClient';
const apiJson = vi.mocked(request);
import OrgMediaSettings from './OrgMediaSettings.svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
addMessages('en', en);
init({ fallbackLocale: 'en', initialLocale: 'en' });

const MB = 1024 * 1024;
const PATH = '/admin/org-admin/settings/media';
const settings = (overrides = {}) => ({
    site_sites: ['wikimedia.org', 'wikipedia.org', 'youtube.com'], extra_sites: ['khanacademy.org'],
    allowed_sites: [], uploads_enabled: false, upload_limit_bytes: null, effective_upload_limit_bytes: 2 * MB,
    site_upload_limit_bytes: 2 * MB, ...overrides
});

describe('outside sites and uploads of an organization', () => {
    beforeEach(() => { cleanup(); vi.resetAllMocks(); people.role = 'user'; });

    it('shows the site list and saves the organization sites, the switch and the limit', async () => {
        apiJson.mockResolvedValueOnce(settings());
        render(OrgMediaSettings, { orgSlug: 'fixture-org' });
        expect(await screen.findByText('wikimedia.org, wikipedia.org, youtube.com')).toBeInTheDocument();
        expect(apiJson).toHaveBeenCalledWith(`${PATH}?org=fixture-org`);
        const sites = screen.getByLabelText(/Sites this organization adds/);
        expect(sites).toHaveValue('khanacademy.org');
        await fireEvent.input(sites, { target: { value: 'khanacademy.org\nhttps://openstax.org/books' } });
        await fireEvent.click(screen.getByLabelText(/may attach files/));
        await fireEvent.click(screen.getByLabelText(/temporary attachments/));
        await fireEvent.input(screen.getByLabelText(/Largest file, in MB/), { target: { value: '0,5' } });
        apiJson.mockResolvedValueOnce(settings({ extra_sites: ['khanacademy.org', 'openstax.org'], uploads_enabled: true,
                                                 upload_limit_bytes: MB / 2 }));
        await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
        expect(apiJson).toHaveBeenLastCalledWith(`${PATH}?org=fixture-org`, { method: 'PUT', body: JSON.stringify({
            extra_sites: ['khanacademy.org', 'https://openstax.org/books'], uploads_enabled: true, creator_uploads_enabled: true, upload_limit_bytes: MB / 2 }) });
        expect(await screen.findByRole('status')).toHaveTextContent('Saved');
        expect(screen.queryByText(/For the whole site/)).not.toBeInTheDocument();
    });

    it('refuses a size that is not a number of MB without calling the server', async () => {
        apiJson.mockResolvedValueOnce(settings());
        render(OrgMediaSettings, {});
        await screen.findByText(/khanacademy|wikimedia/);
        await fireEvent.input(screen.getByLabelText(/Largest file, in MB/), { target: { value: '80' } });
        await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('at most 50');
        expect(apiJson).toHaveBeenCalledTimes(1);
    });

    it('lets a system administrator set the site list and its limit', async () => {
        people.role = 'admin';
        apiJson.mockResolvedValueOnce(settings());
        render(OrgMediaSettings, { orgSlug: 'fixture-org' });
        const list = await screen.findByLabelText(/Sites every organization shows/);
        await fireEvent.input(list, { target: { value: 'wikipedia.org wikimedia.org' } });
        await fireEvent.input(screen.getByLabelText(/organizations that set none/), { target: { value: '3' } });
        await fireEvent.input(screen.getByLabelText(/for all organizations/), { target: { value: '12' } });
        apiJson.mockResolvedValueOnce({ sites: ['wikimedia.org', 'wikipedia.org'], upload_limit_bytes: 3 * MB });
        apiJson.mockResolvedValueOnce(settings({ site_sites: ['wikimedia.org', 'wikipedia.org'], site_upload_limit_bytes: 3 * MB }));
        await fireEvent.click(screen.getAllByRole('button', { name: 'Save' })[1]);
        expect(apiJson).toHaveBeenCalledWith(`${PATH}/site`, { method: 'PUT', body: JSON.stringify({
            sites: ['wikipedia.org', 'wikimedia.org'], upload_limit_bytes: 3 * MB, max_upload_bytes: 12 * MB }) });
        expect(await screen.findByText('wikimedia.org, wikipedia.org')).toBeInTheDocument();
    });
});
