import { afterEach, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/svelte';
import { addMessages, init } from 'svelte-i18n';
import SingleFileSelector from './SingleFileSelector.svelte';
import { apiFetch } from '$lib/services/apiClient';
import en from '$lib/locales/en.json';

vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn() }));
addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });
afterEach(() => {
	cleanup();
	vi.resetAllMocks();
});

const files = ['old.txt', 'choice.txt', 'upload.txt'].map(name => ({ name, path: '/' + name }));
/** @param {string} name */
const option = name => screen.getByRole('radio', { name });
const success = () => Response.json({ path: '/upload.txt' });

async function startUpload(onFilesChanged = vi.fn()) {
	/** @type {(result: Response) => void} */
	let respond = () => { throw new Error('Pending response not initialized'); };
	const pending = new Promise(resolve => { respond = resolve; });
	vi.mocked(apiFetch).mockReturnValueOnce(pending);
	const { container, unmount } = render(SingleFileSelector, {
		userFiles: files, selectedFilePath: '/old.txt', onFilesChanged
	});
	const input = container.querySelector('input[type=file]');
	if (!(input instanceof HTMLInputElement)) throw new Error('Expected the file picker');
	await fireEvent.change(input, {
		target: { files: [new File(['A handout'], 'upload.txt', { type: 'text/plain' })] }
	});
	expect(input).toBeDisabled();
	return { input, respond, unmount, onFilesChanged };
}

it('selects an uploaded reference when the teacher made no later choice', async () => {
	const { input, respond, onFilesChanged } = await startUpload();
	respond(success());
	await waitFor(() => expect(input).toBeEnabled());
	expect(option('upload.txt')).toBeChecked();
	expect(onFilesChanged).toHaveBeenCalledOnce();
});

it('keeps a later radio choice when a slow upload finishes', async () => {
	const { input, respond, onFilesChanged } = await startUpload();
	await fireEvent.click(option('choice.txt'));
	respond(success());
	await waitFor(() => expect(input).toBeEnabled());
	expect(option('choice.txt')).toBeChecked();
	expect(onFilesChanged).toHaveBeenCalledOnce();
});

it('respects a teacher who deliberately returns to the original reference', async () => {
	const { input, respond } = await startUpload();
	await fireEvent.click(option('choice.txt'));
	await fireEvent.click(option('old.txt'));
	respond(success());
	await waitFor(() => expect(input).toBeEnabled());
	expect(option('old.txt')).toBeChecked();
});

it('ignores a successful upload delivered after the selector was closed', async () => {
	const { respond, unmount, onFilesChanged } = await startUpload();
	const signal = vi.mocked(apiFetch).mock.calls[0][1]?.signal;
	unmount();
	respond(success());
	await new Promise(resolve => setTimeout(resolve, 0));
	expect(onFilesChanged).not.toHaveBeenCalled();
	expect(signal?.aborted).toBe(true);
});

it('retains the selection after a failed upload and enables another attempt', async () => {
	const { input, respond, onFilesChanged } = await startUpload();
	respond(new Response(null, { status: 409 }));
	await waitFor(() => expect(input).toBeEnabled());
	expect(option('old.txt')).toBeChecked();
	expect(onFilesChanged).not.toHaveBeenCalled();
});
