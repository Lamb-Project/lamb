import { apiFetch, apiJson } from '$lib/services/apiClient';

export type SpeechService = {
    id: string;
    label: string;
    model: string | null;
    destination: string;
    revision: string;
    formats: string[];
    max_bytes: number;
};

export async function speechServices(signal: AbortSignal): Promise<SpeechService[]> {
    const result = await apiJson('/transcription/providers', {signal});
    if (!Array.isArray(result?.providers)) throw new Error('Invalid service list');
    return result.providers;
}

export function recordingFormat(file: File) {
    return file.name.includes('.') ? file.name.split('.').pop()?.toLowerCase() || '' : '';
}

export class SpeechError extends Error {
    constructor(public status: number) {
        super('Transcription failed');
    }
}

export async function transcribe(service: SpeechService, file: File, language: string, signal: AbortSignal): Promise<string> {
    const query = new URLSearchParams({kind: recordingFormat(file)});
    if (language) query.set('language', language);
    const response = await apiFetch('/transcription/' + encodeURIComponent(service.id) + '?' + query, {
        method: 'POST', signal, body: file, cache: 'no-store',
        headers: {'Content-Type':'application/octet-stream', 'X-Transcription-Revision': service.revision}
    });
    if (!response.ok) throw new SpeechError(response.status);
    const result = await response.json();
    if (typeof result?.text !== 'string' || !result.text.trim()) throw new SpeechError(502);
    return result.text;
}
