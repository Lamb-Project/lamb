import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiFetch } from '$lib/services/apiClient';
import { listFiles, readFile, removeFile, type PersonalFile } from './personalFiles';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';

vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn() }));

const item: PersonalFile = {
    name: 'Ona #2 50%.txt', path: '13/Ona #2 50%.txt', version: 'a7',
    size: 125, modified: 6, kind: 'document', in_use: false
};
const { signal } = new AbortController();
const fetch = vi.mocked(apiFetch);

describe('personal files', () => {
    beforeEach(() => {
        fetch.mockReset().mockResolvedValue(new Response('test'));
    });
    it('passes the current session and cancellation to the listing', async () => {
        fetch.mockResolvedValue(new Response(JSON.stringify({files:[item]})));
        expect(await listFiles('session', signal)).toEqual([item]);
        expect(fetch).toHaveBeenCalledWith('/files/manage', {token:'session',signal});
    });
    it('encodes filenames without changing directory separators', async () => {
        await readFile(item, true, 'session', signal);
        expect(fetch).toHaveBeenCalledWith('/files/content/13/Ona%20%232%2050%25.txt?preview=true&version=a7',
            {token:'session',signal});
    });
    it('sends the version seen at confirmation and reports a stale response', async () => {
        fetch.mockResolvedValue(new Response('stale',{status:412}));
        await expect(removeFile(item, 'session',signal)).rejects.toMatchObject({status:412});
        expect(fetch).toHaveBeenCalledWith('/files/delete/13/Ona%20%232%2050%25.txt', {
            method:'DELETE', headers:{'If-Match':'"a7"'},token:'session',signal
        });
    });
    it('blocks deletion locally for an assistant reference', async () => {
        await expect(removeFile({...item,in_use:true}, 'session',signal)).rejects.toMatchObject({status:409});
        expect(fetch).not.toHaveBeenCalled();
    });
    it('never sends an error response to the preview', async () => {
        fetch.mockResolvedValue(new Response('Cannot load',{status:404}));
        await expect(readFile(item,true,'session',signal)).rejects.toMatchObject({status:404});
    });
    it('includes all messages in all Creator languages', () => {
        for (const language of [ca,es,eu]) {
            expect(Object.keys(language.personalFiles).sort()).toEqual(Object.keys(en.personalFiles).sort());
            expect(Object.values(language.personalFiles).every(value=>value.trim().length>0)).toBe(true);
        }
    });
});
