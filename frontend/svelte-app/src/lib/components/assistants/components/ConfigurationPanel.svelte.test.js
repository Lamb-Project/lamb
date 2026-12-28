import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import ConfigurationPanel from './ConfigurationPanel.svelte';

const capabilities = vi.hoisted(() => (/** @type {any} */ ({ retrieved_images: true })));
vi.mock('$lib/stores/assistantConfigStore', async () => {
	const { readable } = await import('svelte/store');
	return { assistantConfigStore: readable({ systemCapabilities: capabilities }) };
});
addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });
afterEach(() => {
	cleanup();
	for (const key of Object.keys(capabilities)) delete capabilities[key];
	capabilities.retrieved_images = true;
});

it('lets the teacher offer cited files without turning on vision', async () => {
	const label = en.assistants.form.citedDocuments.label;
	const onchange = vi.fn();
	show({ visionEnabled: false, onchange });
	const box = screen.getByLabelText(new RegExp(label));
	expect(box).not.toBeChecked();
	await fireEvent.click(box);
	expect(box).toBeChecked();
	expect(onchange).toHaveBeenCalled();
	cleanup();
	show({ selectedRagProcessor: 'no_rag' });
	expect(screen.queryByText(label)).not.toBeInTheDocument();
});

const text = en.assistants.form.retrievedImages;
const show = (props = {}) => render(ConfigurationPanel, { formState: 'edit', selectedConnector: 'openai', selectedLlm: 'eyes',
	ragProcessors: ['no_rag', 'context_aware_rag'], selectedRagProcessor: 'context_aware_rag', visionEnabled: true, onchange: () => {}, ...props });

it('offers the figures where a model that sees searches the Knowledge Bases', async () => {
	const onchange = vi.fn();
	show({ onchange });
	const box = screen.getByLabelText(new RegExp(text.label));
	expect(box).not.toBeChecked();
	await fireEvent.click(box);
	expect(box).toBeChecked();
	expect(onchange).toHaveBeenCalled();
	await fireEvent.click(screen.getByLabelText(new RegExp(en.assistants.form.vision.label)));
	expect(screen.queryByText(text.label)).not.toBeInTheDocument();
});

it('is not offered without Knowledge Bases or without permission', () => {
	show({ selectedRagProcessor: 'no_rag' });
	expect(screen.queryByText(text.label)).not.toBeInTheDocument();
	cleanup();
	capabilities.retrieved_images = false;
	show();
	expect(screen.queryByText(text.label)).not.toBeInTheDocument();
});

it('says that a saved choice has no effect when the organization withdraws it', () => {
	capabilities.retrieved_images = false;
	show({ retrievedImages: true });
	expect(screen.getByText(text.notAllowed)).toBeInTheDocument();
	expect(screen.getByLabelText(new RegExp(text.label))).toBeChecked();
});

const choice = en.modelChoice;
const list = () => /** @type {HTMLSelectElement} */ (screen.getByLabelText(choice.named));
const models = (/** @type {Element} */ from) => [...from.querySelectorAll('option')].map((o) => o.textContent);
/** @param {Record<string, string[]>} enabled */
const organization = (enabled) => Object.assign(capabilities, {
	connectors: { openai: { available_llms: ['general', 'large', 'disabled'] }, ollama: { available_llms: ['local'] },
		bypass: { available_llms: ['debug-bypass'] } },
	model_roles: { default: { connector: 'openai', llm: 'general' }, fast: { connector: 'openai', llm: 'general' } },
	enabled_text_models: enabled
});

it('offers the enabled models without Advanced mode and says what happens without the chosen one', async () => {
	organization({ openai: ['general', 'large'], ollama: ['local'] });
	const onchange = vi.fn();
	show({ modelRole: 'default', selectedLlm: 'general', onchange });
	const role = screen.getByLabelText(choice.label);
	expect(models(role)).toEqual([choice.default, choice.fast, choice.named]);
	expect(screen.queryByText(choice.later)).not.toBeInTheDocument();
	await fireEvent.change(role, { target: { value: 'named' } });
	expect(screen.getByText(choice.later)).toBeInTheDocument();
	expect(models(list())).toEqual(['general', 'large', 'local']);
	expect([...list().querySelectorAll('optgroup')].map((group) => group.label)).toEqual(['openai', 'ollama']);
	expect(list().selectedOptions[0].textContent).toBe('general');
	onchange.mockClear();
	await fireEvent.change(list(), { target: { value: JSON.stringify(['ollama', 'local']) } });
	expect(onchange).toHaveBeenCalled();
	await fireEvent.click(screen.getByText(en.assistants.form.advancedMode));
	expect(/** @type {HTMLSelectElement} */ (screen.getByLabelText(en.assistants.form.connector.label)).value).toBe('ollama');
	expect(screen.getByText(choice.later)).toBeInTheDocument();
});

it('shows one plain list with one provider, and keeps a saved model that is not in it', () => {
	organization({ openai: ['general'] });
	show({ modelRole: 'named', selectedLlm: 'unseen' });
	expect(list().querySelector('optgroup')).toBeNull();
	expect(models(list())).toEqual([`unseen (${choice.saved})`, 'general']);
});

it('says that no model is enabled', () => {
	organization({});
	show({ modelRole: 'named', selectedConnector: '', selectedLlm: '' });
	expect(models(list())).toEqual([choice.missing]);
});
