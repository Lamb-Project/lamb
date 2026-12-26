import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import { apiJson as request } from '$lib/services/apiClient';
import OrgFigureDescriptions from './OrgFigureDescriptions.svelte';

vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn() }));
const apiJson = vi.mocked(request);
addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });
afterEach(() => { cleanup(); vi.resetAllMocks(); });
const text = en.figureDescriptions;
const { provider, model, saved } = en.knowledge.setting;

it('starts without a model, refuses one that cannot see and can go back to none', async () => {
	const providers = { openai: ['eyes', 'words'], ollama: [] };
	apiJson.mockResolvedValueOnce({ chosen: null, providers });
	render(OrgFigureDescriptions, { orgSlug: 'biology' });
	expect(await screen.findByLabelText(provider)).toHaveValue('');
	expect(screen.queryByLabelText(model)).toBeNull();
	await fireEvent.change(screen.getByLabelText(provider), { target: { value: 'openai' } });
	await fireEvent.input(screen.getByLabelText(model), { target: { value: 'words' } });
	apiJson.mockRejectedValueOnce(new Error('no_pictures'));
	await fireEvent.click(screen.getByRole('button', { name: en.common.save }));
	expect(await screen.findByRole('alert')).toHaveTextContent(text.problem.no_pictures);
	apiJson.mockResolvedValueOnce({ chosen: { provider: 'openai', model: 'eyes', ready: true }, providers });
	await fireEvent.input(screen.getByLabelText(model), { target: { value: ' eyes ' } });
	await fireEvent.click(screen.getByRole('button', { name: en.common.save }));
	expect(await screen.findByRole('status')).toHaveTextContent(saved);
	expect(apiJson).toHaveBeenLastCalledWith('/admin/org-admin/settings/figure-descriptions?org=biology',
		{ method: 'PUT', body: JSON.stringify({ provider: 'openai', model: 'eyes' }) });
	await fireEvent.change(screen.getByLabelText(provider), { target: { value: '' } });
	apiJson.mockResolvedValueOnce({ chosen: null, providers });
	await fireEvent.click(screen.getByRole('button', { name: en.common.save }));
	expect(apiJson).toHaveBeenLastCalledWith(expect.any(String), { method: 'PUT', body: JSON.stringify({ provider: '', model: '' }) });
});
