import { afterEach, beforeEach, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/svelte';
import '@testing-library/jest-dom/vitest';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';
import AssistantAvailability from './AssistantAvailability.svelte';
import { apiJson } from '$lib/services/apiClient';

vi.mock('$lib/services/apiClient', () => ({ apiJson: vi.fn(), apiAxios: {} }));
const api = vi.mocked(apiJson);
const messages = {en, ca, es, eu};
for (const [code, data] of Object.entries(messages)) addMessages(code, data);
init({fallbackLocale:'en', initialLocale:'en'});
beforeEach(async () => { api.mockReset(); await locale.set('en'); });
afterEach(cleanup);

const draft = { id: 8, name: 'Poetry', enabled: true };

it.each(Object.entries(messages))('locks the published state with an explanation in %s', async (code, data) => {
    await locale.set(code);
    render(AssistantAvailability, { props: { assistant: {...draft, published:true}, onsaved: vi.fn() } });
    const button = screen.getByRole('button');
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('title', data.assistantAvailability.unpublish);
    expect(screen.getByText(data.assistantAvailability.enabled)).toBeVisible();
    expect(api).not.toHaveBeenCalled();
});

it('shows availability without controls for a shared assistant', () => {
    render(AssistantAvailability, {props:{assistant: {...draft, enabled:false}, editable:false, onsaved: vi.fn()}});
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.getByText('Disabled')).toBeVisible();
});

it.each([8, '8'])('updates list or detail ID %s only after server confirmation', async id => {
    const onsaved = vi.fn();
    api.mockResolvedValue({assistant_id:8, enabled:true});
    render(AssistantAvailability, {props:{assistant: {...draft, id, enabled:false}, onsaved}});
    await fireEvent.click(screen.getByRole('button', {name:'Enable Poetry'}));
    await waitFor(() => expect(onsaved).toHaveBeenCalledWith(true));
    expect(api).toHaveBeenCalledWith('/assistant/8/enabled', {method:'PATCH', body:'{"enabled":true}'});
});

it('keeps the previous state on failure or a mismatched reply', async () => {
    const onsaved = vi.fn();
    api.mockRejectedValueOnce(new Error('Rejected')).mockResolvedValueOnce({assistant_id:18, enabled:false});
    render(AssistantAvailability, {props:{assistant: draft, onsaved}});
    for (let i=0; i<2; ++i) {
        await fireEvent.click(screen.getByRole('button', {name:'Disable Poetry'}));
        expect(await screen.findByRole('alert')).toHaveTextContent(en.assistantAvailability.failed);
        expect(screen.getByText('Enabled')).toBeVisible();
    }
    expect(onsaved).not.toHaveBeenCalled();
});
