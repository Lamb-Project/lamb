import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiFetch } from '$lib/services/apiClient';
import { imageSettings, modelList, setImageAccess } from './imageSettings';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';

vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn() }));

const api = vi.mocked(apiFetch);
const { signal } = new AbortController();
const settings = {enabled:true, allow_by_default:false, models:['image'], default_model:'image', has_key:true};

describe('organization image settings', () => {
    beforeEach(() => {
        api.mockReset().mockResolvedValue(new Response(JSON.stringify({...settings,api_key:'discard'})));
    });
    it('sends the target organization without putting secrets in the URL or read result', async () => {
        expect(await imageSettings('a & b',signal)).toEqual(settings);
        expect(api).toHaveBeenCalledWith('/admin/org-admin/settings/images?org=a%20%26%20b',{signal});
    });
    it('leaves the key unchanged when updating other settings', async () => {
        const change = { enabled:true,allow_by_default:false,models:['image'],default_model:'image',clear_key:false };
        await imageSettings(null,signal,{...change,api_key:'  '});
        expect(api).toHaveBeenCalledWith('/admin/org-admin/settings/images', expect.objectContaining({
            signal, method:'PUT', body:JSON.stringify(change)
        }));
    });
    it('filters error details and only returns known translation codes', async () => {
        api.mockResolvedValue(new Response('{"detail":{"code":"Private"}}', {status:422}));
        await expect(imageSettings(null,signal)).rejects.toThrow(/^failed$/);
        api.mockResolvedValue(new Response('{"detail":{"code":"chooseDefault"}}', {status:422}));
        await expect(imageSettings(null,signal)).rejects.toThrow(/^chooseDefault$/);
    });
    it('shows each distinct supported ID once', () => {
        expect(modelList('a\r\nb\r\n a  \n\n')).toEqual(['a','b']);
    });
    it.each([true, false, null])('persists %s to the selected organization', async enabled => {
        api.mockResolvedValue(new Response(JSON.stringify({image_access:enabled})));
        await setImageAccess(13,enabled,'a & b',signal);
        expect(api).toHaveBeenCalledWith('/admin/org-admin/users/13/image-access?org=a%20%26%20b',
            expect.objectContaining({signal, method:'PUT',body:JSON.stringify({enabled})}));
    });
    it('has translations in all four languages', () => {
        for (const language of [ca,es,eu]) {
            expect(Object.keys(language.imageAccess).sort()).toEqual(Object.keys(en.imageAccess).sort());
            expect(Object.keys(language.imageSettings).sort()).toEqual(Object.keys(en.imageSettings).sort());
        }
    });
});
