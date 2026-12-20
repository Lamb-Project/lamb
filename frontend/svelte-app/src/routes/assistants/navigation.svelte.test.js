import { render, screen, fireEvent, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import { goto } from '$app/navigation';
import { getAssistantById } from '$lib/services/assistantService';
import Page from './+page.svelte';

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => ({ base: '' }));
vi.mock('$app/stores', async () => {
    const { readable } = await import('svelte/store');
    return { page: readable({ url: new URL('http://localhost/assistants?view=detail&id=42') }) };
});
vi.mock('$lib/services/assistantService', () => ({ getAssistantById: vi.fn() }));
vi.mock('$lib/config', () => ({ getConfig: () => ({ api: { baseUrl: '/', lambServer: '/' } }) }));
vi.mock('$lib/components/AssistantsList.svelte', () => ({ default: () => {} }));
vi.mock('$lib/components/assistants/AssistantForm.svelte', () => ({ default: () => {} }));
vi.mock('$lib/components/promptTemplates/PromptTemplatesContent.svelte', () => ({ default: () => {} }));

const team = vi.hoisted(() => ({ member: false, support: false }));
vi.mock('$lib/session/team', async importOriginal => ({
    ...await importOriginal(),
    get workspace() { return team.member ? { team: { role: 'member' }, support: team.support } : null; },
    get teamMember() { return team.member; }
}));

addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });

beforeEach(() => {
    vi.spyOn(console, 'log').mockImplementation(() => {});
    vi.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => {
    cleanup();
    team.member = team.support = false;
    vi.restoreAllMocks();
    vi.resetAllMocks();
});

it.each([
    ['success', 'Create Assistant', '/assistants?view=create'],
    ['failure', 'Create Assistant', '/assistants?view=create'],
    ['success', 'My Assistants', '/assistants'],
    ['success', 'Shared with Me', '/assistants?view=shared'],
    ['success', 'Prompt Templates', '/assistants?view=templates'],
    ['success', 'unmount', '']
])('ignores a late detail %s after leaving the detail view (%s)', async (mode, tab, target) => {
    /** @type {() => void} */
    let finish = () => { throw new Error('Missing request'); };
    vi.mocked(getAssistantById).mockReturnValueOnce(new Promise((resolve, reject) => {
        finish = () => mode === 'failure'
            ? reject(new Error('Offline'))
            : resolve({ id: 42, name: 'Old lesson', description: 'Sample' });
    }));
    const view = render(Page);
    await tick();
    expect(getAssistantById).toHaveBeenCalledWith(42);
    if (!target) view.unmount();
    else {
        await fireEvent.click(screen.getByRole('button', { name: tab }));
        expect(goto).toHaveBeenCalledWith(target, expect.anything());
    }
    vi.mocked(goto).mockClear();
    finish();
    await tick();
    expect(goto).not.toHaveBeenCalled();
});

it.each([
    [false, false, false, true, ''],
    [true, false, false, true, 'Ask the Team owner to publish or share it.'],
    [true, false, true, true, 'Learners see your changes immediately.'],
    [true, true, false, true, ''],
    [true, false, false, false, '']
])('guides a Team member on their own assistant (member %s, support %s, live %s, owned %s)', async (member, support, published, is_owner, message) => {
    team.member = !!member;
    team.support = !!support;
    vi.mocked(getAssistantById).mockResolvedValueOnce({
        id: 42, name: 'Old lesson', description: 'Sample', is_owner, published
    });
    render(Page);
    await screen.findByRole('heading', { name: 'Assistant properties' });
    const hint = screen.queryByTestId('team-publication-guidance');
    if (support) {
        expect(screen.queryAllByRole('button', { name: /^(Edit|Delete|Publish|Unpublish)$/ })).toHaveLength(0);
    }
    if (message) {
        expect(hint?.textContent).toContain(message);
        expect(screen.queryByRole('button', { name: /^(Un)?[Pp]ublish$/ })).toBeNull();
    } else {
        expect(hint).toBeNull();
    }
});
