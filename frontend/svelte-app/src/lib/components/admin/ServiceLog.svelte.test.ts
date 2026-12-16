import '@testing-library/jest-dom/vitest';
import { vi, it, expect, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/svelte';
import { init, locale } from 'svelte-i18n';
import { apiJson } from '$lib/services/apiClient';
import ServiceLog from './ServiceLog.svelte';

vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));
const item = {organization:'Sciences',slug:'sci',service:'model',reason:'timeout',last_seen:1797275912,occurrences:23};
const view = {items:[item],occurrences:23,total:1};
beforeEach(() => {
    init({fallbackLocale:'en',initialLocale:'en'});
    vi.resetAllMocks();
});
afterEach(() => cleanup());

it.each([['en','Service log','Timed out'],['es','Registro de servicios','Tiempo de espera agotado'],
    ['ca','Registre de serveis','S’ha esgotat el temps d’espera'],['eu','Zerbitzuen erregistroa','Itxaronaldia agortu da']])(
    'reports only the current organization in %s', async (language,title,reason) => {
        await locale.set(language);
        vi.mocked(apiJson).mockResolvedValue(view);
        render(ServiceLog,{orgSlug:'science & art'});
        await waitFor(() => expect(apiJson).toHaveBeenCalledWith(
            '/admin/org-admin/service-log?limit=10&offset=0&org=science+%26+art',expect.anything()));
        await fireEvent.click(screen.getByRole('button',{name:title}));
        expect(await screen.findByText(reason)).toBeVisible();
        expect(screen.queryByText(/Sciences/)).toBeNull();
    }
);
it('shows site-wide organization names, pages and retries without showing raw failures', async () => {
    await locale.set('en');
    vi.mocked(apiJson).mockResolvedValueOnce({items:Array(10).fill(item),occurrences:231,total:11})
        .mockResolvedValueOnce({items:[{...item,organization:'History'}],occurrences:231,total:11})
        .mockRejectedValueOnce(new Error('private credential')).mockResolvedValueOnce({items:[],total:0,occurrences:0});
    render(ServiceLog,{site:true});
    await fireEvent.click(screen.getByRole('button',{name:'Service log'}));
    expect((await screen.findAllByText(/Sciences/)).length).toBe(10);
    await fireEvent.click(screen.getByRole('button',{name:'Next'}));
    expect(await screen.findByText(/History/)).toBeVisible();
    expect(apiJson).toHaveBeenLastCalledWith('/admin/service-log?limit=10&offset=10',expect.anything());
    await fireEvent.click(screen.getByRole('button',{name:'Previous'}));
    expect(await screen.findByText('Could not load service history.')).toBeVisible();
    expect(screen.queryByText(/private credential/)).toBeNull();
    await fireEvent.click(screen.getByRole('button',{name:'Refresh'}));
    expect(await screen.findByText('No failures recorded.')).toBeVisible();
});
