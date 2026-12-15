import { afterEach, beforeEach, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, within, waitFor } from '@testing-library/svelte';
import '@testing-library/jest-dom/vitest';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';
import PublicationMeter from '../PublicationMeter.svelte';
import PublicationQuotas from './PublicationQuotas.svelte';
import { apiJson } from '$lib/services/apiClient';

vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));
const api = vi.mocked(apiJson);
for (const [code, messages] of Object.entries({ en, ca, es, eu })) addMessages(code, messages);
init({fallbackLocale:'en', initialLocale:'en'});
beforeEach(async () => { api.mockReset(); await locale.set('en'); });
afterEach(cleanup);

/** @type {import('$lib/services/publicationQuotas').Usage} */
const usage = { published_assistants_count:4, max_published_assistants:5, quota_source:'system', can_publish:true };
const creator = { ...usage, id:7, name:'Writer', email:'writer@example.invalid', user_override:null };
const result = { users:[creator], total:1, offset:0, limit:25,
    organization_default:null, system_default:5, max_published_assistants:5 };
const org = 'school & lab';
const root = '/admin/organizations/school%20%26%20lab/quotas';

it('shows the count with warnings at 80 percent and at the limit', async () => {
    const {rerender} = render(PublicationMeter,{usage});
    expect(screen.getByText('Published 4/5')).toHaveClass('bg-amber-100');
    await rerender({usage:{...usage, published_assistants_count:5, can_publish:false}});
    expect(screen.getByText('Published 5/5')).toHaveClass('bg-red-100');
    expect(screen.getByText(/Unpublish an assistant/)).toBeInTheDocument();
    await rerender({usage:{...usage, max_published_assistants:null, quota_source:'exempt'}});
    expect(screen.getByText(/Exempt/)).toBeInTheDocument();
    expect(screen.queryByText(/Unpublish an assistant/)).not.toBeInTheDocument();
});

it('represents zero separately from the reset to the organization default', async () => {
    api.mockResolvedValueOnce(result).mockResolvedValueOnce({}).mockResolvedValueOnce({
        ...result, users:[{ ...creator, max_published_assistants:0, user_override:0, quota_source:'user', can_publish:false }]
    }).mockResolvedValueOnce({}).mockResolvedValueOnce(result);
    render(PublicationQuotas,{org});
    const row = within(await screen.findByRole('listitem'));
    const input = row.getByLabelText('Personal limit · Writer');
    await fireEvent.input(input,{target:{value:'0'}});
    await fireEvent.click(row.getByRole('button',{name:'Save'}));
    await row.findByText('Limit reached');
    expect(api).toHaveBeenNthCalledWith(2, '/admin/users/7/quota', {
        method:'PUT',body:JSON.stringify({max_published_assistants:0})
    });
    await fireEvent.click(row.getByRole('button',{name:'Use default'}));
    await row.findByText('Published 4/5');
    expect(api).toHaveBeenNthCalledWith(4, '/admin/users/7/quota', {
        method:'PUT',body:JSON.stringify({max_published_assistants:null})
    });
});

it('keeps unsaved limits after a refused change without sending the user list', async () => {
    api.mockResolvedValueOnce(result).mockRejectedValueOnce(new Error('Denied'));
    render(PublicationQuotas,{org});
    const field = await screen.findByLabelText('Organization default');
    await fireEvent.input(field,{target:{value:'10'}});
    await fireEvent.click(screen.getAllByRole('button',{name:'Save'})[0]);
    expect(await screen.findByRole('alert')).toHaveTextContent('Denied');
    expect(api).toHaveBeenNthCalledWith(2, root, {method:'PUT',body:JSON.stringify({max_published_assistants:10})});
    expect(field).toHaveValue(10);
    expect(screen.queryByText('Publication limit saved.')).not.toBeInTheDocument();
});

it('requests only one page and resets the offset when searching', async () => {
    api.mockResolvedValueOnce({...result,total:26})
        .mockResolvedValueOnce({...result, offset:25,total:26}).mockResolvedValueOnce(result);
    render(PublicationQuotas,{org});
    await fireEvent.click(await screen.findByRole('button',{name:'Next'}));
    await waitFor(()=>expect(screen.getByRole('button',{name:'Previous'})).toBeEnabled());
    expect(api.mock.calls[1][0]).toContain(root + '?offset=25&limit=25');
    const field = screen.getByRole('searchbox');
    await fireEvent.input(field,{target:{value:'Ana & Pau'}});
    await fireEvent.click(screen.getByRole('button',{name:'Search'}));
    await waitFor(()=>expect(api).toHaveBeenCalledTimes(3));
    expect(api.mock.calls[2][0]).toBe(root + '?offset=0&limit=25&search=Ana+%26+Pau');
});

it.each([ca,es,eu])('provides all capacity labels in each locale', messages => {
    expect(Object.keys(messages.publicationQuota)).toEqual(Object.keys(en.publicationQuota));
    expect(Object.values(messages.publicationQuota).every(v=>v.trim().length>0)).toBe(true);
});
