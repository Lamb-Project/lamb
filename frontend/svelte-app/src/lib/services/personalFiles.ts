import { apiFetch } from '$lib/services/apiClient';

export type PersonalFile = {
    name: string;
    path: string;
    kind: 'document' | 'image';
    size: number;
    modified: number;
    version: string;
    in_use: boolean;
};

function reference(file: PersonalFile) {
    return file.path.split('/').map(encodeURIComponent).join('/');
}

export class FileRequestError extends Error {
    status: number;
    constructor(status: number) {
        super('File request failed');
        this.status = status;
    }
}

async function request(path: string, token: string, signal: AbortSignal, options: RequestInit = {}) {
    const response = await apiFetch('/files/' + path, { ...options, token, signal });
    if (!response.ok) throw new FileRequestError(response.status);
    return response;
}

export async function listFiles(token: string, signal: AbortSignal): Promise<PersonalFile[]> {
    const data = await (await request('manage', token, signal)).json();
    if (!Array.isArray(data.files)) throw new FileRequestError(502);
    return data.files;
}

export function readFile(file: PersonalFile, preview: boolean, token: string, signal: AbortSignal) {
    const params = new URLSearchParams({ preview: String(preview), version: file.version });
    return request('content/' + reference(file) + '?' + params, token, signal);
}

export async function removeFile(file: PersonalFile, token: string, signal: AbortSignal) {
    if (file.in_use) throw new FileRequestError(409);
    await request('delete/' + reference(file), token, signal, {
        method: 'DELETE', headers: { 'If-Match': '"' + file.version + '"' }
    });
}

export function saveDownload(data: Blob, name: string) {
    const url = URL.createObjectURL(data);
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    link.click();
    // Give the browser time to consume the URL after the click.
    setTimeout(() => URL.revokeObjectURL(url), 30000);
}
