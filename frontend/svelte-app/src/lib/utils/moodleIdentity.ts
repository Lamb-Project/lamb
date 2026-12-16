export interface MoodleAccount {
    base_url: string;
    moodle_user_id: number;
    username: string;
    connected_at?: string;
    release?: string;
}

export interface MoodleStatus {
    settings: {enabled: boolean; base_url: string};
    connected: boolean;
    connection: MoodleAccount | null;
    approval_preferences: {advanced_mode: boolean};
}

export interface MoodleCourse {
    id: number;
    fullname: string;
    shortname: string;
    my_roles_status?: string | null;
    my_roles?: {name?: string | null; shortname: string}[] | null;
}

export interface MoodleInventory {
    connection: MoodleAccount;
    release: string;
    courses: MoodleCourse[];
}

function object(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && !Array.isArray(value);
}

function id(value: unknown): value is number {
    return typeof value === 'number' && Number.isSafeInteger(value) && value > 0;
}

function account(value: unknown): value is MoodleAccount {
    return object(value) && id(value.moodle_user_id) &&
        typeof value.base_url === 'string' && !!value.base_url &&
        typeof value.username === 'string' && !!value.username &&
        (value.release === undefined || typeof value.release === 'string') &&
        (value.connected_at === undefined || typeof value.connected_at === 'string');
}

export function preferences(value: unknown) {
    if (!object(value) || typeof value.advanced_mode !== 'boolean') throw new Error('Invalid preferences');
    return {advanced_mode: value.advanced_mode};
}

export function readStatus(value: unknown): MoodleStatus {
    if (!object(value) || typeof value.connected !== 'boolean' || !object(value.settings) ||
        typeof value.settings.enabled !== 'boolean' || typeof value.settings.base_url !== 'string' ||
        (value.settings.enabled && !value.settings.base_url) ||
        (value.connection != null && !account(value.connection))) throw new Error('Invalid Moodle status');
    const connection = value.connection ?? null;
    if (value.connected && (!connection || !value.settings.enabled || connection.base_url !== value.settings.base_url)) {
        throw new Error('Inconsistent Moodle status');
    }
    return {
        settings: {enabled: value.settings.enabled, base_url: value.settings.base_url},
        connected: value.connected, connection, approval_preferences: preferences(value.approval_preferences)
    };
}

export function confirmedAccount(value: unknown, site: string) {
    if (!object(value) || value.connected !== true || !account(value.connection) || value.connection.base_url !== site) {
        throw new Error('Missing Moodle confirmation');
    }
    return value.connection;
}

export function disconnected(value: unknown) {
    return object(value) && value.connected === false && value.connection == null;
}

function course(value: unknown): value is MoodleCourse {
    return object(value) && id(value.id) && typeof value.fullname === 'string' && typeof value.shortname === 'string' &&
        (value.my_roles_status == null || typeof value.my_roles_status === 'string') &&
        (value.my_roles == null || (Array.isArray(value.my_roles) && value.my_roles.every(role =>
            object(role) && typeof role.shortname === 'string' && (role.name == null || typeof role.name === 'string'))));
}

/** A response from a previous connection must never replace the active instructor or their courses. */
export function inventory(value: unknown, expected: MoodleAccount): MoodleInventory {
    if (!object(value) || !account(value.connection) ||
        value.connection.moodle_user_id !== expected.moodle_user_id ||
        value.connection.base_url !== expected.base_url ||
        value.connection.connected_at !== expected.connected_at ||
        typeof value.release !== 'string' || !Array.isArray(value.courses) ||
        !value.courses.every(course) || new Set(value.courses.map(row => row.id)).size !== value.courses.length) {
        throw new Error('Invalid Moodle overview');
    }
    return {connection: value.connection, courses: value.courses, release: value.release};
}

export function command(value: unknown, site: string, platform: string): string {
    if (!object(value) || value.base_url !== site || value.platform !== platform ||
        typeof value.command !== 'string' || !value.command.trim()) throw new Error('Invalid Moodle command');
    return value.command;
}
