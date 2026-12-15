import { apiFetch } from '$lib/services/apiClient';

export type ImageSettings = {
    enabled: boolean;
    allow_by_default: boolean;
    models: string[];
    default_model: string;
    has_key: boolean;
};

export function modelList(text: string) {
    return Array.from(new Set(text.split(/\r?\n/).map(line => line.trim()).filter(Boolean)));
}

const errors = ['invalidModel', 'chooseDefault', 'needKey', 'invalidKey', 'disableBeforeClear'];

export async function imageSettings(slug: string | null, signal: AbortSignal,
    update?: Omit<ImageSettings, 'has_key'> & { api_key: string; clear_key: boolean }): Promise<ImageSettings> {
    const path = '/admin/org-admin/settings/images' + (slug ? '?org=' + encodeURIComponent(slug) : '');
    const response = await apiFetch(path, update ? {
        signal, method: 'PUT', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({...update, api_key:update.api_key.trim() || undefined})
    } : {signal});
    const result = await response.json();
    if (!response.ok) {
        const code = result?.detail?.code;
        throw new Error(errors.includes(code) ? code : 'failed');
    }
    const {enabled, has_key, models, default_model, allow_by_default} = result;
    return {enabled, has_key, models, default_model, allow_by_default};
}

export async function setImageAccess(id: number, enabled: boolean | null, slug: string | null, signal: AbortSignal) {
    const path = '/admin/org-admin/users/' + id + '/image-access' + (slug ? '?org=' + encodeURIComponent(slug) : '');
    const response = await apiFetch(path, {
        method:'PUT', signal, headers:{'Content-Type':'application/json'}, body:JSON.stringify({enabled})
    });
    if (!response.ok || (await response.json()).image_access !== enabled) throw new Error('failed');
}
