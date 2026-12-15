/** Validate the public part of the site-wide LTI 1.1 tool configuration. */
export type Settings = {
    launch_url: string | null;
    source: 'database' | 'environment';
    oauth_consumer_key: string;
    oauth_consumer_secret_set: boolean;
    updated_at: number | null;
};

function record(data: unknown): data is Record<string, unknown> {
    return !!data && typeof data === 'object' && !Array.isArray(data);
}

export function readSettings(data: unknown): Settings | null {
    if (!record(data) || (data.source !== 'database' && data.source !== 'environment')
        || typeof data.oauth_consumer_key !== 'string'
        || (data.launch_url != null && typeof data.launch_url !== 'string')
        || (data.updated_at != null && (typeof data.updated_at !== 'number' || !Number.isFinite(data.updated_at))))
        return null;
    const configured = data.oauth_consumer_secret_set;
    const legacy = data.oauth_consumer_secret_masked;
    if (configured !== undefined && typeof configured !== 'boolean') return null;
    if (configured === undefined && legacy !== '********' && legacy !== '(not set)') return null;
    return {
        source: data.source,
        launch_url: data.launch_url ?? null,
        oauth_consumer_key: data.oauth_consumer_key,
        oauth_consumer_secret_set: configured ?? (legacy === '********'),
        updated_at: data.updated_at ?? null
    };
}

export function submission(key: string, secret: string) {
    if (!key.trim() || !secret.trim()) return null;
    return { oauth_consumer_key: key.trim(), oauth_consumer_secret: secret.trim() };
}

export function confirmed(data: unknown, key: string): boolean {
    return record(data) && data.success === true && data.oauth_consumer_key === key;
}
