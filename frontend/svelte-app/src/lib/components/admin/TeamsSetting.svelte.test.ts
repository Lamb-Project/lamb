import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { locale } from '$lib/i18n';
import { user } from '$lib/stores/userStore';
import { apiJson } from '$lib/services/apiClient';
import Settings from './TeamsSetting.svelte';

vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));
vi.mock('$lib/stores/userStore', async () => {
    const { subscribe, set } = (await import('svelte/store')).writable({ token: '' });
    return { user: { subscribe, setToken: (token: string) => set({ token }) } };
});
vi.mock('$lib/i18n', async () => ({ locale: (await import('svelte/store')).writable('en') }));

const root = '/admin/org-admin/teams';
const team = { team_id: 7, name: 'Calculus', member_count: 2 };
const members = [{ display_name: 'Marie', role: 'owner' }, { display_name: 'Ana', role: 'member' }];
function page(data: unknown[], total = data.length, offset = 0) {
    return { data, pagination: { offset, limit: 20, total } };
}
function button(name: string | RegExp) {
    return screen.getByRole('button', { name });
}
const api = vi.mocked(apiJson);
beforeEach(() => {
    vi.resetAllMocks();
    user.setToken('one');
    locale.set('en');
    api.mockImplementation(async (path) => {
        if (path.includes('/settings/teams')) return { enabled: false };
        if (path.includes('/members')) return page(members);
        return page([team]);
    });
});
afterEach(cleanup);

it('loads names on demand even with creation off and never offers Team actions', async () => {
    render(Settings, { org: 'a & b' });
    await waitFor(() => expect(screen.getByRole('checkbox')).toBeEnabled());
    expect(screen.getByRole('checkbox')).not.toBeChecked();
    expect(api).toHaveBeenCalledTimes(1);
    await fireEvent.click(button('Teams and members'));
    await screen.findByText('Calculus');
    expect(api.mock.calls[1][0]).toBe(root + '?org=a+%26+b&limit=20&offset=0');
    expect(screen.queryByText('Marie')).toBeNull();
    await fireEvent.click(button(/Calculus/));
    await screen.findByText('Marie');
    expect(api.mock.calls[2][0]).toBe(root + '/7/members?org=a+%26+b&limit=20&offset=0');
    expect(screen.getByText('Owner')).toBeVisible();
    expect(screen.getByText('Ana')).toBeVisible();
    expect(screen.getByText('Member')).toBeVisible();
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.queryByRole('button', { name: /open team|invite|manage|remove|publish/i })).toBeNull();
    expect(api.mock.calls.slice(1).every(([, options]) => options?.cache === 'no-store' && !options.method)).toBe(true);
    await fireEvent.click(button('Teams and members'));
    expect(screen.queryByText('Marie')).toBeNull();
});

it('keeps the query and current Team page separate from the member page', async () => {
    render(Settings, { org: 'east' });
    await fireEvent.click(button('Teams and members'));
    await screen.findByText('Calculus');
    const first = Array.from({ length: 20 }, (_, i) => ({ ...team, team_id: i + 10, name: 'Other ' + i }));
    api.mockResolvedValueOnce(page(first, 21));
    await fireEvent.input(screen.getByRole('searchbox'), { target: { value: 'à & x' } });
    await fireEvent.click(button('Search'));
    await screen.findByText('Other 0');
    api.mockResolvedValueOnce(page([team], 21, 20));
    await fireEvent.click(button('Next'));
    await screen.findByText('Calculus');
    await fireEvent.click(button(/Calculus/));
    await screen.findByText('Ana');
    expect(api.mock.calls.at(-1)?.[0]).toBe(root + '/7/members?org=east&limit=20&offset=0');
    api.mockResolvedValueOnce(page([team], 21, 20));
    await fireEvent.click(button('Back to Teams'));
    await screen.findByText('Calculus');
    expect(screen.getByRole('searchbox')).toHaveValue('à & x');
    expect(api.mock.calls.at(-1)?.[0]).toBe(root + '?org=east&limit=20&offset=20&search=%C3%A0+%26+x');
});

it('discards a late roster when leaving a Team or switching the signed-in account', async () => {
    render(Settings, { org: 'east' });
    await fireEvent.click(button('Teams and members'));
    await screen.findByText('Calculus');
    let finish!: (value: unknown) => void;
    api.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    await fireEvent.click(button(/Calculus/));
    const signal = api.mock.calls.at(-1)?.[1]?.signal;
    await fireEvent.click(button('Back to Teams'));
    await screen.findByText('Calculus');
    expect(signal?.aborted).toBe(true);
    finish(page(members));
    await fireEvent.click(button(/Calculus/));
    await screen.findByText('Marie');
    user.setToken('two');
    await waitFor(() => expect(screen.queryByText('Marie')).toBeNull());
    expect(screen.queryByText('Ana')).toBeNull();
});

it('offers a retry instead of presenting a failed or incomplete list as empty', async () => {
    render(Settings, { org: 'home' });
    await waitFor(() => expect(screen.getByRole('checkbox')).toBeEnabled());
    api.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ data: [] }).mockResolvedValueOnce(page([]));
    await fireEvent.click(button('Teams and members'));
    await screen.findByRole('alert');
    await fireEvent.click(button('Try again'));
    await screen.findByRole('alert');
    await fireEvent.click(button('Try again'));
    await screen.findByText('No Teams found.');
});

it.each([['en', 'Teams and members'], ['ca', 'Equips i membres'],
    ['es', 'Equipos y miembros'], ['eu', 'Taldeak eta kideak']])('labels the directory in %s', async (code, title) => {
    locale.set(code);
    render(Settings, { org: 'home' });
    await fireEvent.click(button(title));
    await screen.findByText('Calculus');
});
