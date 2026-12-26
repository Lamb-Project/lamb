import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import DocumentCorrections from './DocumentCorrections.svelte';
import { correctItem, getFigures, getItem, requestSummary } from '$lib/services/libraryService';
import { figureImage } from '$lib/services/libraryDocument';

vi.mock('$lib/services/libraryService', () => ({ getFigures: vi.fn(), correctItem: vi.fn(), getItem: vi.fn(), requestSummary: vi.fn() }));
vi.mock('$lib/services/libraryDocument', () => ({ figureImage: vi.fn() }));
addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });
const text = en.documentCorrections;
/** @param {string} name @param {string} description @param {string} [original] */
const figure = (name, description, original = description) => ({ name, page: 3, description, original, corrected: description !== original });
const props = { organizationId: 7, libraryId: 'lib', itemId: 'one', item: /** @type {any} */ ({ id: 'one', title: 'guide.pdf', summary: null, summary_service: null }) };
const saveButton = () => screen.getByRole('button', { name: en.common.save });
/** @param {string} name */
const field = (name) => screen.getByLabelText(new RegExp(name.replace('.', '\\.')));

beforeEach(() => {
	vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:figure', revokeObjectURL: vi.fn() }));
	vi.mocked(figureImage).mockResolvedValue(new Blob(['x']));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.resetAllMocks(); });

it('sends in one request only what the teacher changed', async () => {
	vi.mocked(getFigures).mockResolvedValue([figure('a.png', 'A sand filter'), figure('b.png', 'A logo'), figure('c.png', 'Mine', 'Imported'), figure('d.png', 'Kept')]);
	vi.mocked(correctItem).mockResolvedValue(/** @type {any} */ ({ title: 'River guide' }));
	const onsaved = vi.fn();
	render(DocumentCorrections, { ...props, onsaved });
	await waitFor(() => expect(field('a.png')).toBeInTheDocument());
	expect(saveButton()).toBeDisabled();
	await fireEvent.input(screen.getByLabelText(text.title), { target: { value: ' River guide ' } });
	await fireEvent.input(field('a.png'), { target: { value: 'Three layers of sand' } });
	await fireEvent.input(field('b.png'), { target: { value: '' } });
	expect(screen.getByText(text.leftOut)).toBeInTheDocument();
	// Among the buttons that bring back a description, the last is that of the figure corrected before.
	await fireEvent.click(/** @type {HTMLElement} */ (screen.getAllByRole('button', { name: text.original }).at(-1)));
	vi.mocked(getFigures).mockResolvedValue([figure('a.png', 'Three layers of sand', 'A sand filter')]);
	await fireEvent.click(saveButton());
	expect(correctItem).toHaveBeenCalledWith('lib', 'one', { title: 'River guide', figures: { 'a.png': 'Three layers of sand', 'b.png': '', 'c.png': null } });
	expect(await screen.findByRole('status')).toHaveTextContent(text.saved);
	expect(onsaved).toHaveBeenCalledWith('River guide');
	expect(saveButton()).toBeDisabled();
});

it('keeps what the teacher wrote when it cannot be saved', async () => {
	vi.mocked(getFigures).mockResolvedValue([figure('a.png', '')]);
	vi.mocked(correctItem).mockRejectedValue(new Error('private detail'));
	render(DocumentCorrections, props);
	await waitFor(() => expect(field('a.png')).toBeInTheDocument());
	await fireEvent.input(field('a.png'), { target: { value: 'A pump' } });
	await fireEvent.click(saveButton());
	expect(await screen.findByRole('alert')).toHaveTextContent(text.saveFailed);
	expect(field('a.png')).toHaveValue('A pump');
	expect(document.body.textContent).not.toContain('private detail');
});

it('loads the pictures of a long document a few at a time', async () => {
	vi.mocked(getFigures).mockResolvedValue(Array.from({ length: 12 }, (_, at) => figure(`p${at}.png`, 'x')));
	render(DocumentCorrections, props);
	await waitFor(() => expect(figureImage).toHaveBeenCalledTimes(10));
	await fireEvent.click(screen.getByRole('button', { name: text.more }));
	await waitFor(() => expect(figureImage).toHaveBeenCalledTimes(12));
	expect(screen.queryByRole('button', { name: text.more })).toBeNull();
});

it('asks the model for a summary only on request, and keeps what the teacher writes meanwhile', async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	vi.mocked(getFigures).mockResolvedValue([]);
	const service = { provider: 'openai', model: 'fast', ready: true };
	const summary = (/** @type {string} */ status, words = '', problem = /** @type {string | null} */ (null)) => ({ status, text: words, corrected: false, problem });
	const item = { ...props.item, summary: summary('failed', '', 'key_refused'), summary_service: service };
	render(DocumentCorrections, { ...props, item });
	expect(await screen.findByText(new RegExp(text.reason.key_refused.slice(0, 40)))).toBeInTheDocument();
	expect(screen.getByText('The text of the document is sent to fast (openai).')).toBeInTheDocument();
	vi.mocked(requestSummary).mockResolvedValue({ ...item, summary: summary('pending') });
	await fireEvent.click(screen.getByRole('button', { name: text.summarize }));
	expect(await screen.findByText(text.summaryWaiting)).toBeInTheDocument();
	vi.mocked(getItem).mockResolvedValue({ ...item, summary: summary('ready', 'About water.') });
	await vi.advanceTimersByTimeAsync(3000);
	await waitFor(() => expect(screen.getByLabelText(text.summary)).toHaveValue('About water.'));
	expect(saveButton()).toBeDisabled();

	vi.mocked(requestSummary).mockResolvedValue({ ...item, summary: summary('pending', 'About water.') });
	await fireEvent.click(screen.getByRole('button', { name: text.summarizeAgain }));
	await fireEvent.input(screen.getByLabelText(text.summary), { target: { value: 'Mine' } });
	vi.mocked(getItem).mockResolvedValue({ ...item, summary: summary('ready', 'Another one.') });
	await vi.advanceTimersByTimeAsync(3000);
	await waitFor(() => expect(screen.queryByText(text.summaryWaiting)).toBeNull());
	expect(screen.getByLabelText(text.summary)).toHaveValue('Mine');
	vi.mocked(correctItem).mockResolvedValue({ ...item, summary: { ...summary('ready', 'Mine'), corrected: true } });
	await fireEvent.click(saveButton());
	expect(correctItem).toHaveBeenCalledWith('lib', 'one', { summary: 'Mine' });
});

it('offers no model when the administrator has not allowed it', async () => {
	vi.mocked(getFigures).mockResolvedValue([]);
	render(DocumentCorrections, props);
	expect(await screen.findByLabelText(text.summary)).toBeInTheDocument();
	expect(screen.queryByRole('button', { name: text.summarize })).toBeNull();
});
