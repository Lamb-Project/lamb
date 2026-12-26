import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import DocumentCorrections from './DocumentCorrections.svelte';
import { correctItem, getFigures } from '$lib/services/libraryService';
import { figureImage } from '$lib/services/libraryDocument';

vi.mock('$lib/services/libraryService', () => ({ getFigures: vi.fn(), correctItem: vi.fn() }));
vi.mock('$lib/services/libraryDocument', () => ({ figureImage: vi.fn() }));
addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });
const text = en.documentCorrections;
/** @param {string} name @param {string} description @param {string} [original] */
const figure = (name, description, original = description) => ({ name, page: 3, description, original, corrected: description !== original });
const props = { organizationId: 7, libraryId: 'lib', itemId: 'one', title: 'guide.pdf' };
const saveButton = () => screen.getByRole('button', { name: en.common.save });
/** @param {string} name */
const field = (name) => screen.getByLabelText(new RegExp(name.replace('.', '\\.')));

beforeEach(() => {
	vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:figure', revokeObjectURL: vi.fn() }));
	vi.mocked(figureImage).mockResolvedValue(new Blob(['x']));
});
afterEach(() => { cleanup(); vi.resetAllMocks(); });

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
