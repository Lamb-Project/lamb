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

addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });

beforeEach(() => {
    vi.spyOn(console, 'log').mockImplementation(() => {});
    vi.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => {
    cleanup();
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
