import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import { apiJson as request } from '$lib/services/apiClient';
import OrgEmbeddings from './OrgEmbeddings.svelte';

vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));
const apiJson = vi.mocked(request);
addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });
afterEach(() => { cleanup(); vi.resetAllMocks(); });
const text = en.knowledge.setting;

it('saves a model that answers and explains one that does not', async () => {
    const providers = { openai: 'small', ollama: 'nomic' };
    apiJson.mockResolvedValueOnce({ chosen: { provider: 'openai', model: 'large' }, providers });
    render(OrgEmbeddings, { orgSlug: 'biology' });
    expect(await screen.findByLabelText(text.model)).toHaveValue('large');
    await fireEvent.change(screen.getByLabelText(text.provider), { target: { value: 'ollama' } });
    expect(screen.getByLabelText(text.model)).toHaveValue('nomic');
    apiJson.mockRejectedValueOnce(new Error('model_missing'));
    await fireEvent.click(screen.getByRole('button', { name: text.save }));
    expect(await screen.findByRole('alert')).toHaveTextContent(en.knowledge.problem.model_missing);
    apiJson.mockResolvedValueOnce({ chosen: { provider: 'ollama', model: 'nomic' }, providers });
    await fireEvent.click(screen.getByRole('button', { name: text.save }));
    expect(await screen.findByRole('status')).toHaveTextContent(text.saved);
    expect(apiJson).toHaveBeenLastCalledWith('/admin/org-admin/settings/embeddings?org=biology',
        { method: 'PUT', body: JSON.stringify({ provider: 'ollama', model: 'nomic' }) });
});

it('sends the administrator to the API settings when there is no provider', async () => {
    apiJson.mockResolvedValueOnce({ chosen: null, providers: {} });
    render(OrgEmbeddings);
    expect(await screen.findByText(text.none)).toBeInTheDocument();
});
